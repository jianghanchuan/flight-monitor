"""
Expedia 探针 — 看搜索结果页是什么结构。

Expedia URL 模板 (round-trip):
  https://www.expedia.com/Flights-Search?
    trip=roundtrip
    &leg1=from:PVG,to:CTS,departure:02/04/2027TANYT
    &leg2=from:CTS,to:PVG,departure:02/14/2027TANYT
    &options=cabinclass:economy
    &passengers=adults:1
    &mode=search
"""
import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import quote

from playwright.async_api import async_playwright
from playwright_stealth import Stealth


def build_expedia_url(origin: str, dest: str, out: str, back: str | None = None) -> str:
    """out/back is YYYY-MM-DD → Expedia 需要 MM/DD/YYYY"""
    def fmt(d):
        y, m, dd = d.split("-")
        return f"{m}/{dd}/{y}"
    if back:
        params = (
            f"trip=roundtrip"
            f"&leg1=from:{origin},to:{dest},departure:{fmt(out)}TANYT"
            f"&leg2=from:{dest},to:{origin},departure:{fmt(back)}TANYT"
        )
    else:
        params = (
            f"trip=oneway"
            f"&leg1=from:{origin},to:{dest},departure:{fmt(out)}TANYT"
        )
    return (
        "https://www.expedia.com/Flights-Search?"
        + params
        + "&options=cabinclass:economy&passengers=adults:1&mode=search"
    )


async def main(rid: str = "PVG-CTS-RT", headed: bool = False):
    # 直接用 routes 里的参数,跟 Google Flights 那套保持一致
    sys.path.insert(0, str(Path(__file__).parent))
    from routes import ROUTES
    route = next(r for r in ROUTES if r["id"] == rid)
    url = build_expedia_url(route["origin"], route["dest"], route["out"], route.get("back"))
    print(f"Route: {route['label']}")
    print(f"URL: {url}\n")

    # 用真实 Chrome 二进制 + persistent context(保留 cookies,绕反爬效果好)
    user_data_dir = Path.home() / ".cache" / "flight_monitor_chrome"
    user_data_dir.mkdir(parents=True, exist_ok=True)

    async with Stealth().use_async(async_playwright()) as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=not headed,
            channel="chrome",  # 用系统真实 Chrome,不是 bundled chromium
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
            locale="en-US",
            timezone_id="America/Los_Angeles",
            viewport={"width": 1440, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        browser = ctx

        # Warmup: 先去首页,让 cookies / JS challenge 跑完
        print("Warmup: visiting expedia.com home...")
        try:
            await page.goto("https://www.expedia.com/", wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(5000)
            print(f"  home title: {await page.title()!r}")
        except Exception as e:
            print(f"  home navigate error: {e}")

        print(f"\nGoing to search URL...")
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            print(f"navigate error: {e}")

        print(f"After load, URL = {page.url}")
        await page.wait_for_timeout(10000)
        print(f"After wait, URL = {page.url}")
        print(f"Title: {await page.title()}")

        out_dir = Path(__file__).parent / "data"
        await page.screenshot(path=str(out_dir / f"expedia_{rid}.png"), full_page=True)

        # 看看页面里有多少 "$" / "¥" / 价格元素
        info = await page.evaluate(
            """() => {
                const text = document.body.innerText || '';
                const hasUSD = /\\$\\d/.test(text);
                const hasCNY = /[¥￥]/.test(text);
                const hasResults = text.toLowerCase().includes('flight');
                // 找出疑似价格的元素
                const priceEls = Array.from(document.querySelectorAll('*'))
                    .filter(el => /^\\$?\\d{2,5}(\\.\\d+)?$/.test((el.innerText||'').trim()))
                    .slice(0, 10)
                    .map(el => ({text: el.innerText.trim(), tag: el.tagName, cls: el.className.slice(0, 50)}));
                return {
                    title: document.title,
                    body_len: text.length,
                    hasUSD, hasCNY, hasResults,
                    sample_text: text.slice(0, 500),
                    price_els: priceEls,
                };
            }"""
        )
        print(json.dumps(info, indent=2, ensure_ascii=False))

        # 等用户看下浏览器
        if headed:
            print("Sleeping 20s in headed mode for inspection...")
            await page.wait_for_timeout(20000)

        await browser.close()


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "PVG-CTS-RT"
    headed = "--headed" in sys.argv
    asyncio.run(main(rid, headed=headed))
