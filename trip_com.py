"""
Trip.com 抓取器。

Trip.com (携程国际版) 是除 Google Flights 之外目前能稳定抓的数据源。
Expedia / Kayak / Skyscanner / Priceline 都用 Akamai/PerimeterX 反爬,
对 datacenter VPN IP 直接拒绝。Trip.com 反爬温和。

URL 格式:
  https://www.trip.com/flights/showfarefirst?
    dcity=pvg&acity=cts&ddate=2027-02-04&rdate=2027-02-14
    &triptype=rt&class=y&adult=1

innerText 结构 (每条 .result-item.J_FlightItem):
  [Cheapest]\n[- N% CO2e]\n{Airline}\n
  {depart_time}\n{depart_airport_code}T?\n
  {duration like "5h 50m"}\n{layover like "55m in Seoul"}\n
  {arrive_time}\n{arrive_airport}\n[+1 (跨日)]
  US${price}\n{Round-trip|One-way}\nSelect\n
"""
from __future__ import annotations
import asyncio
import json
import re
from datetime import datetime
from pathlib import Path

from playwright.async_api import Page, TimeoutError as PWTimeout
from playwright_stealth import Stealth
from playwright.async_api import async_playwright

from routes import query_id
from scraper import FlightOption, QueryResult, dump_json


# USD → CNY 换算系数 (粗略, 用于跟 Google Flights CNY 价对齐显示)
# 春节档汇率波动小,这个误差 ±3% 可接受
USD_TO_CNY = 7.15


def build_trip_url(origin: str, dest: str, out: str, back: str | None = None) -> str:
    if back:
        return (
            f"https://www.trip.com/flights/showfarefirst?"
            f"dcity={origin.lower()}&acity={dest.lower()}"
            f"&ddate={out}&rdate={back}&triptype=rt&class=y&adult=1"
        )
    return (
        f"https://www.trip.com/flights/showfarefirst?"
        f"dcity={origin.lower()}&acity={dest.lower()}"
        f"&ddate={out}&triptype=ow&class=y&adult=1"
    )


def parse_trip_row(inner_text: str) -> FlightOption | None:
    """
    解析一个 Trip.com .result-item 的 innerText。
    """
    lines = [l.strip() for l in inner_text.split("\n") if l.strip()]
    if not lines:
        return None

    # 价格: 形如 "US$957" 或 "US$1,022"
    price_native = ""
    price_usd: int | None = None
    for l in lines:
        m = re.match(r"US\$\s*([\d,]+)", l)
        if m:
            price_native = l
            price_usd = int(m.group(1).replace(",", ""))
            break
    if price_usd is None:
        return None
    price_cny = round(price_usd * USD_TO_CNY)

    # 时间: HH:MM 形式,前两个是去程的出发/到达,
    # 对 round-trip 模式 trip.com 在 showfarefirst 视图里只显示去程时间
    time_re = re.compile(r"^\d{1,2}:\d{2}$")
    times = [l for l in lines if time_re.match(l)]
    depart = times[0] if times else ""
    arrive = times[1] if len(times) >= 2 else ""

    # 时长: "5h 50m" 或 "17h 15m"
    dur_m = re.search(r"(\d+h(?:\s*\d+m)?)", inner_text)
    duration_raw = dur_m.group(1) if dur_m else ""
    # 标准化成 "5 hr 50 min" 跟 Google Flights 一致
    duration = ""
    dm = re.match(r"(\d+)h(?:\s*(\d+)m)?", duration_raw)
    if dm:
        h = int(dm.group(1))
        mn = int(dm.group(2)) if dm.group(2) else 0
        duration = f"{h} hr" + (f" {mn} min" if mn else "")

    # 中转: 三种格式
    #   "55m in Seoul" / "2h 45m in Tokyo" — 单次 layover 带时长
    #   "2 stops in Beijing, Tokyo" — 多段中转无单段时长
    #   "1 stop in Hong Kong" — 单次但只给地点
    layovers = []      # 带时长的 layover: [(h, m, city)]
    stops_explicit = 0  # 从 "N stops in ..." 行直接读出的 stop 数
    for line in lines:
        # 先匹配 "N stops in City1, City2" / "N stop in City"
        m_stops = re.match(r"(\d+)\s+stops?\s+in\s+(.+)", line, re.I)
        if m_stops:
            stops_explicit = max(stops_explicit, int(m_stops.group(1)))
            cities = m_stops.group(2).strip()
            layovers.append((0, 0, cities))
            continue
        # 再匹配 "Xh Ym in City"
        m = re.match(r"(?:(\d+)h\s*)?(?:(\d+)m\s*)?in\s+(.+)", line)
        if m and (m.group(1) or m.group(2)):
            h = int(m.group(1) or 0)
            mn = int(m.group(2) or 0)
            city = m.group(3).strip()
            layovers.append((h, mn, city))

    # stops 数: 优先显式数,其次 layover 条数
    stops = stops_explicit if stops_explicit else len([l for l in layovers if l[0] or l[1]])
    max_layover_hr = max((h for h, mn, c in layovers), default=0)
    stop_detail = "; ".join(
        ((f"{h} hr " if h else "") + (f"{mn} min " if mn else "") + f"in {c}").strip()
        for h, mn, c in layovers
    )[:160]

    # 航司: 取"第一个 HH:MM 时间行"之前最后一个非 tag 行
    # Trip.com 排序: [Cheapest/Best Value][Promo 横幅][真实航司]HH:MM ...
    skip_tag = re.compile(
        r"^(Cheapest|Best Value|Recommended|Direct|Fastest|"
        r"-?\s*\d+%\s*CO2e|US\$|Round-trip|One-way|Select|View Details|"
        r"<\d+ left|\+\d+|\d{1,2}:\d{2}|\d+h(?:\s*\d+m)?)$",
        re.I,
    )
    # 促销横幅常包含冒号 + Tour/Free/Discount/Hotel/Stopover 等
    promo_kw = re.compile(r"(:|tour|free\b|discount|hotel|stopover|saver|deal|app[- ]only)", re.I)
    airport_code = re.compile(r"^[A-Z]{3}(T\d|D|T)?$")

    pre_time_lines = []
    for l in lines:
        if time_re.match(l): break
        if skip_tag.match(l): continue
        if airport_code.match(l): continue
        if promo_kw.search(l): continue
        pre_time_lines.append(l)
    # 取最后一个非过滤行作为航司 — 通常最接近时间的就是真实航司
    airlines = pre_time_lines[-1][:80] if pre_time_lines else ""

    return FlightOption(
        price_cny=price_cny,
        airlines=airlines,
        stops=stops,
        stop_detail=stop_detail,
        duration=duration,
        depart_time=depart,
        arrive_time=arrive,
        raw_aria=inner_text[:300],
        max_layover_hr=max_layover_hr,
        source="Trip.com",
        price_native=price_native,
    )


async def scrape_query_trip(page: Page, query: dict) -> QueryResult:
    url = build_trip_url(query["origin"], query["dest"], query["out_date"], query["back_date"])
    qid = query_id(query["trip_id"], query["hub"], query["leg"],
                   query["origin"], query["dest"], query["out_date"], query["back_date"])
    result = QueryResult(
        query_id=qid,
        trip_id=query["trip_id"], hub=query["hub"], leg=query["leg"],
        origin=query["origin"], dest=query["dest"],
        out_date=query["out_date"], back_date=query["back_date"],
        trip_type=query["trip_type"], url=url,
        scraped_at=datetime.now().isoformat(timespec="seconds"),
    )

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
    except PWTimeout:
        result.error = "navigation timeout"
        return result

    # Trip.com 用 JS 加载结果, 等够时间
    appeared = False
    for _ in range(8):
        await page.wait_for_timeout(2500)
        cnt = await page.evaluate(
            "() => document.querySelectorAll('[class*=\"FlightItem\"]').length"
        )
        if cnt > 0:
            appeared = True
            await page.wait_for_timeout(2000)  # 让所有价格 settle
            break

    if not appeared:
        result.error = "no flight items appeared"
        return result

    rows = await page.evaluate(
        """() => Array.from(document.querySelectorAll('[class*="FlightItem"]'))
            .slice(0, 15)
            .map(r => r.innerText)"""
    )
    for raw in rows:
        opt = parse_trip_row(raw)
        if opt and opt.price_cny:
            result.options.append(opt)

    # 去重 + 排序
    seen = set()
    unique = []
    for o in sorted(result.options, key=lambda x: x.price_cny or 9_999_999):
        key = (o.price_cny, o.depart_time, o.arrive_time, o.airlines)
        if key in seen: continue
        seen.add(key)
        unique.append(o)
    result.options = unique[:10]
    return result


async def scrape_queries_trip(queries: list[dict], headless: bool = True) -> list[QueryResult]:
    user_data_dir = Path.home() / ".cache" / "flight_monitor_chrome" / "trip"
    user_data_dir.mkdir(parents=True, exist_ok=True)
    results: list[QueryResult] = []

    async with Stealth().use_async(async_playwright()) as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=headless, channel="chrome",
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            locale="en-US", timezone_id="Asia/Hong_Kong",
            viewport={"width": 1440, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        for i, q in enumerate(queries, 1):
            short = f"{q['origin']}-{q['dest']} {q['out_date']}" + (f"~{q['back_date']}" if q['back_date'] else "")
            print(f"  [Trip {i}/{len(queries)}] {short}")
            r = await scrape_query_trip(page, q)
            n = len(r.options); low = f"¥{r.options[0].price_cny:,}" if r.options else "—"
            err = f" ERROR: {r.error}" if r.error else ""
            print(f"      → {n} opts, lowest {low}{err}")
            results.append(r)
            await page.wait_for_timeout(2500)
        await ctx.close()
    return results
