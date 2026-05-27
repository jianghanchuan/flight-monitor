"""探出 Trip.com 价格 + 航班结构的精确 CSS selectors"""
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
        await page.wait_for_timeout(10000)

        # 找出所有含价格的元素,展示它们的 class/structure
        result = await page.evaluate(
            """() => {
                // 1) 找出所有含 $/USD/¥ 的 element
                const priceEls = [];
                document.querySelectorAll('*').forEach(el => {
                    const t = (el.innerText||'').trim();
                    // 严格匹配 $XXX 或 US$XXX 格式
                    const m = t.match(/^(US)?\\$\\s*(\\d{2,5})$/);
                    if (m && el.children.length === 0) {
                        priceEls.push({
                            price: m[2],
                            tag: el.tagName,
                            class: el.className.slice(0, 80),
                            xpath: (() => {
                                let p = el, parts = [];
                                while (p && p.tagName !== 'BODY') {
                                    const tg = p.tagName.toLowerCase();
                                    const cls = (p.className||'').split(' ')[0];
                                    parts.unshift(cls ? `${tg}.${cls.slice(0,20)}` : tg);
                                    p = p.parentElement;
                                    if (parts.length > 4) break;
                                }
                                return parts.join(' > ');
                            })(),
                        });
                    }
                });

                // 2) 找出疑似航班 row 的 selectors
                const candidates = [
                    '.flight-item', '[class*="flight-item"]', '[class*="flightItem"]',
                    '[class*="result-item"]', '[class*="FlightItem"]',
                    '[data-testid*="flight"]', '[class*="list-item"]',
                ];
                const rowSelectors = {};
                for (const sel of candidates) {
                    try {
                        rowSelectors[sel] = document.querySelectorAll(sel).length;
                    } catch (e) { rowSelectors[sel] = 'err'; }
                }

                return {
                    priceCount: priceEls.length,
                    priceSample: priceEls.slice(0, 8),
                    rowSelectors,
                };
            }"""
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        await ctx.close()


if __name__ == "__main__":
    asyncio.run(main())
