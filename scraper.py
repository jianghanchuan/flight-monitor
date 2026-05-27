"""
Google Flights 抓取器。

新接口: scrape_query(page, query) — 接受 expand_queries() 产出的 query dict。
向后兼容老接口已删除, 调用方一律走 run.py 编排。

策略保持不变:
- 自然语言 q= 参数构造搜索 URL,绕开 protobuf tfs= 的复杂度
- 强制 hl=en + curr=CNY + gl=us 拿到稳定的 EN DOM 选择器
- 遇到 "Oops, something went wrong" 自动 Reload 重试
"""
from __future__ import annotations
import asyncio
import json
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from playwright.async_api import async_playwright, Page, TimeoutError as PWTimeout

from routes import query_id, expand_queries, AIRPORT_CN


@dataclass
class FlightOption:
    price_cny: int | None
    airlines: str
    stops: int
    stop_detail: str
    duration: str
    depart_time: str
    arrive_time: str
    raw_aria: str = ""
    max_layover_hr: int = 0
    source: str = "Google Flights"
    price_native: str = ""


@dataclass
class QueryResult:
    """每个 query 一份结果。query_id 字段供 UI 索引。"""
    query_id: str
    trip_id: str
    hub: str
    leg: str | None
    origin: str
    dest: str
    out_date: str
    back_date: str | None
    trip_type: str
    url: str
    options: list[FlightOption] = field(default_factory=list)
    error: str | None = None
    scraped_at: str = ""


def build_url(origin: str, dest: str, out: str, back: str | None = None) -> str:
    if back:
        q = f"Flights to {dest} from {origin} on {out} through {back}"
    else:
        q = f"Flights to {dest} from {origin} on {out} oneway"
    return f"https://www.google.com/travel/flights?hl=en&curr=CNY&gl=us&q={quote(q)}"


# ---- 解析 -----------------------------------------------------------------

_PRICE_RE = re.compile(r"¥\s*([\d,]+)|CN¥\s*([\d,]+)|￥\s*([\d,]+)")


def parse_price(text: str) -> int | None:
    m = _PRICE_RE.search(text)
    if not m: return None
    val = next(g for g in m.groups() if g)
    return int(val.replace(",", ""))


def parse_option(aria: str, inner_text: str) -> FlightOption | None:
    text = inner_text
    price = parse_price(text)
    if price is None: return None

    lines = [l.strip() for l in text.split("\n") if l.strip()]
    time_pattern = re.compile(r"^\d{1,2}:\d{2}\s*(?:AM|PM)?$", re.I)
    times = [l for l in lines if time_pattern.match(l)]
    depart = times[0] if len(times) >= 1 else ""
    arrive = times[1] if len(times) >= 2 else ""

    dur_m = re.search(r"(\d+\s*hr(?:\s*\d+\s*min)?)", text)
    duration = dur_m.group(1) if dur_m else ""

    if re.search(r"\bnonstop\b", text, re.I):
        stops = 0
    else:
        stops_m = re.search(r"(\d+)\s*stop", text, re.I)
        stops = int(stops_m.group(1)) if stops_m else 0

    stop_detail = ""
    max_layover_hr = 0
    if stops > 0:
        stop_lines = [l for l in lines if re.search(r"\d+\s*hr.*[A-Z]{3}", l)]
        stop_lines = [l for l in stop_lines if any(c.isupper() for c in l[-5:])]
        stop_detail = "; ".join(stop_lines)[:160]
        for ml in re.finditer(r"(\d+)\s*hr", stop_detail):
            max_layover_hr = max(max_layover_hr, int(ml.group(1)))

    airlines = ""
    for i, l in enumerate(lines):
        if re.fullmatch(r"\d+\s*hr(?:\s*\d+\s*min)?", l):
            if i > 0:
                prev = lines[i - 1]
                # 跳过 GF 的 UI label 标签 (Fastest/Cheapest/Best)
                if prev.lower() in ("fastest", "cheapest", "best", "recommended"):
                    prev = lines[i - 2] if i >= 2 else prev
                if not time_pattern.match(prev) and "–" not in prev and "—" not in prev:
                    airlines = prev[:80]
            break

    return FlightOption(
        price_cny=price, airlines=airlines, stops=stops, stop_detail=stop_detail,
        duration=duration, depart_time=depart, arrive_time=arrive,
        raw_aria=text[:300], max_layover_hr=max_layover_hr,
    )


# ---- 抓取 -----------------------------------------------------------------

async def scrape_query(page: Page, query: dict) -> QueryResult:
    url = build_url(query["origin"], query["dest"], query["out_date"], query["back_date"])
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
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    except PWTimeout:
        result.error = "page navigation timeout"
        return result

    price_appeared = False
    for _ in range(3):
        await page.wait_for_timeout(3500)
        body = (await page.text_content("body") or "")
        if "Oops" in body or "went wrong" in body:
            try:    await page.click("text=Reload", timeout=2500)
            except Exception: await page.reload()
            continue
        try:
            await page.wait_for_function(
                "() => /[¥￥]\\s*\\d/.test(document.body.innerText)",
                timeout=15000,
            )
            price_appeared = True
            break
        except PWTimeout: continue

    if not price_appeared:
        result.error = "no price text appeared"
        return result

    await page.wait_for_timeout(1500)
    items = await page.evaluate(
        """() => {
            const out = [];
            for (const el of document.querySelectorAll('li')) {
                const t = el.innerText || '';
                if (!/[¥￥]/.test(t)) continue;
                if (t.length < 20 || t.length > 1500) continue;
                out.push({aria: el.getAttribute('aria-label') || '', text: t});
                if (out.length >= 15) break;
            }
            return out;
        }"""
    )

    for item in items:
        opt = parse_option(item["aria"], item["text"])
        if opt and opt.price_cny:
            result.options.append(opt)

    # 去重 + 排序
    seen, unique = set(), []
    for o in sorted(result.options, key=lambda x: x.price_cny or 9_999_999):
        key = (o.price_cny, o.duration)
        if key in seen:
            for u in unique:
                if (u.price_cny, u.duration) == key:
                    if not u.depart_time and o.depart_time: u.depart_time = o.depart_time
                    if not u.arrive_time and o.arrive_time: u.arrive_time = o.arrive_time
                    if not u.airlines and o.airlines: u.airlines = o.airlines
                    if not u.stop_detail and o.stop_detail: u.stop_detail = o.stop_detail
            continue
        seen.add(key)
        unique.append(o)
    result.options = unique[:10]
    return result


async def scrape_queries_gf(queries: list[dict], headless: bool = True) -> list[QueryResult]:
    results: list[QueryResult] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless, args=[
            "--disable-blink-features=AutomationControlled",
        ])
        context = await browser.new_context(
            locale="en-US", timezone_id="Asia/Shanghai",
            user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
            viewport={"width": 1440, "height": 900},
        )
        page = await context.new_page()
        for i, q in enumerate(queries, 1):
            short = f"{q['origin']}-{q['dest']} {q['out_date']}" + (f"~{q['back_date']}" if q['back_date'] else "")
            print(f"  [GF {i}/{len(queries)}] {short}")
            r = await scrape_query(page, q)
            n = len(r.options); low = f"¥{r.options[0].price_cny:,}" if r.options else "—"
            err = f" ERROR: {r.error}" if r.error else ""
            print(f"      → {n} opts, lowest {low}{err}")
            results.append(r)
            await page.wait_for_timeout(2500)
        await browser.close()
    return results


def dump_json(results: list, path: Path) -> None:
    data = [asdict(r) if hasattr(r, "__dataclass_fields__") else r for r in results]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    print(f"Saved {len(data)} queries → {path}")
