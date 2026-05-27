"""Skyscanner 探针"""
import asyncio
import json
import sys
from pathlib import Path

from playwright.async_api import async_playwright
from playwright_stealth import Stealth


def build_sky_url(origin: str, dest: str, out: str, back: str | None = None) -> str:
    """
    Skyscanner URL: https://www.skyscanner.net/transport/flights/{orig}/{dest}/YYMMDD/[YYMMDD/]
    日期用 YYMMDD 两位数字格式
    """
    def yymmdd(d):
        y, m, dd = d.split("-")
        return f"{y[2:]}{m}{dd}"
    if back:
        return f"https://www.skyscanner.net/transport/flights/{origin.lower()}/{dest.lower()}/{yymmdd(out)}/{yymmdd(back)}/"
    return f"https://www.skyscanner.net/transport/flights/{origin.lower()}/{dest.lower()}/{yymmdd(out)}/"


async def main(rid: str = "PVG-CTS-RT", headed: bool = False):
    sys.path.insert(0, str(Path(__file__).parent))
    from routes import ROUTES
    route = next(r for r in ROUTES if r["id"] == rid)
    url = build_sky_url(route["origin"], route["dest"], route["out"], route.get("back"))
    print(f"Route: {route['label']}\nURL: {url}\n")

    user_data_dir = Path.home() / ".cache" / "flight_monitor_chrome"
    async with Stealth().use_async(async_playwright()) as p:
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir), headless=not headed, channel="chrome",
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            locale="en-US", timezone_id="America/Los_Angeles",
            viewport={"width": 1440, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            print(f"navigate error: {e}")

        print(f"Title: {await page.title()!r}")
        for i in range(12):
            await page.wait_for_timeout(2500)
            body = (await page.text_content("body") or "")[:3000]
            if any(k in body for k in ["$", "¥", "CN¥"]):
                print(f"  price-like content seen after {(i+1)*2.5:.0f}s")
                break

        out_dir = Path(__file__).parent / "data"
        await page.screenshot(path=str(out_dir / f"sky_{rid}.png"), full_page=False)

        info = await page.evaluate(
            """() => {
                const text = document.body.innerText || '';
                const isBlocked = /captcha|access denied|robot|automated|verify you're human|press & hold/i.test(text);
                return {
                    title: document.title,
                    body_sample: text.slice(0, 600),
                    isBlocked,
                    body_len: text.length,
                };
            }"""
        )
        print(json.dumps(info, indent=2, ensure_ascii=False))
        if headed: await page.wait_for_timeout(20000)
        await ctx.close()


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "PVG-CTS-RT"
    asyncio.run(main(rid, headed="--headed" in sys.argv))
