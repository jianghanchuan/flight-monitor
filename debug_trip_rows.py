"""提取 Trip.com 实际航班 row 的结构"""
import asyncio
import json
import sys
from pathlib import Path
from playwright.async_api import async_playwright
from playwright_stealth import Stealth

sys.path.insert(0, str(Path(__file__).parent))
from routes import ROUTES
from debug_trip import build_trip_url


async def main():
    route = next(r for r in ROUTES if r["id"] == "PVG-CTS-RT")
    url = build_trip_url(route["origin"], route["dest"], route["out"], route.get("back"))

    user_data_dir = Path.home() / ".cache" / "flight_monitor_chrome" / "trip"
    async with Stealth().use_async(async_playwright()) as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir), headless=True, channel="chrome",
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            locale="en-US", timezone_id="Asia/Hong_Kong",
            viewport={"width": 1440, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        # 充分等待 JS 加载结果
        await page.wait_for_timeout(15000)

        result = await page.evaluate(
            """() => {
                const rows = document.querySelectorAll('[class*="FlightItem"]');
                return Array.from(rows).slice(0, 5).map((r, i) => ({
                    idx: i,
                    class: r.className.slice(0, 100),
                    innerText: r.innerText.slice(0, 600),
                }));
            }"""
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
