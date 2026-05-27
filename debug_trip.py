"""Trip.com 深入探针"""
import asyncio
import json
import sys
from pathlib import Path
from playwright.async_api import async_playwright
from playwright_stealth import Stealth


def build_trip_url(origin, dest, out, back=None):
    if back:
        return (
            f"https://www.trip.com/flights/showfarefirst?dcity={origin.lower()}&acity={dest.lower()}"
            f"&ddate={out}&rdate={back}&triptype=rt&class=y&adult=1"
        )
    return (
        f"https://www.trip.com/flights/showfarefirst?dcity={origin.lower()}&acity={dest.lower()}"
        f"&ddate={out}&triptype=ow&class=y&adult=1"
    )


async def main(rid="PVG-CTS-RT", headed=False):
    sys.path.insert(0, str(Path(__file__).parent))
    from routes import ROUTES
    route = next(r for r in ROUTES if r["id"] == rid)
    url = build_trip_url(route["origin"], route["dest"], route["out"], route.get("back"))
    print(f"Route: {route['label']}\nURL: {url}\n")

    user_data_dir = Path.home() / ".cache" / "flight_monitor_chrome" / "trip"
    user_data_dir.mkdir(parents=True, exist_ok=True)

    async with Stealth().use_async(async_playwright()) as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir), headless=not headed, channel="chrome",
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            locale="en-US", timezone_id="Asia/Hong_Kong",
            viewport={"width": 1440, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            print(f"navigate error: {e}")

        print(f"Initial title: {await page.title()!r}")
        print(f"Initial URL  : {page.url}")

        # Trip.com 加载较慢, 等久点
        for sec in [4, 8, 14, 20]:
            await page.wait_for_timeout(sec * 1000 - (sum([4, 8, 14, 20][:[4, 8, 14, 20].index(sec)]) * 1000) if sec > 4 else sec * 1000)
            body = await page.text_content("body") or ""
            has_price = any(k in body for k in ["$", "¥", "CNY", "USD"])
            print(f"  t≈{sec}s: body_len={len(body)} title={await page.title()!r} has_price={has_price}")
            if has_price and len(body) > 5000:
                break

        out_dir = Path(__file__).parent / "data"
        await page.screenshot(path=str(out_dir / f"trip_{rid}.png"), full_page=False)

        info = await page.evaluate(
            """() => {
                const text = document.body.innerText || '';
                const flightRows = document.querySelectorAll(
                    '[data-testid*="flight"], [class*="flight-item"], [class*="FlightItem"], [class*="result-item"]'
                ).length;
                // 找数字价格
                const priceEls = Array.from(document.querySelectorAll('div, span'))
                    .filter(el => /^(\\$|¥|CNY|USD)\\s*\\d{2,5}/.test((el.innerText||'').trim()))
                    .slice(0, 8)
                    .map(el => ({text: el.innerText.trim().slice(0,40), cls: el.className.slice(0,40)}));
                return {
                    title: document.title,
                    url: location.href,
                    body_len: text.length,
                    flightRows,
                    priceEls,
                    bodySample: text.slice(0, 300),
                };
            }"""
        )
        print(json.dumps(info, indent=2, ensure_ascii=False))
        if headed: await page.wait_for_timeout(30000)
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "PVG-CTS-RT", "--headed" in sys.argv))
