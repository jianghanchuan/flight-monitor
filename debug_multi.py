"""快速并行探针:同时验证多个 OTA 哪个能过反爬"""
import asyncio
from pathlib import Path
from playwright.async_api import async_playwright
from playwright_stealth import Stealth


SITES = [
    ("Trip.com (intl)", "https://www.trip.com/flights/showfarefirst?dcity=pvg&acity=cts&ddate=2027-02-04&rdate=2027-02-14&triptype=rt&class=y&adult=1"),
    ("Priceline",       "https://www.priceline.com/m/fly/search/PVG-CTS-20270204/CTS-PVG-20270214/?cabin-class=ECO&num-adults=1"),
    ("Momondo",         "https://www.momondo.com/flight-search/PVG-CTS/2027-02-04/2027-02-14"),
    ("CheapOair",       "https://www.cheapoair.com/Air/SearchResults?dt=Round&dpt=02%2F04%2F2027&rdt=02%2F14%2F2027&adt=1&dpt_dt=PVG&arr_dt=CTS&cls=Economy"),
]


async def probe_one(p, name: str, url: str):
    user_data_dir = Path.home() / ".cache" / "flight_monitor_chrome"
    ctx = await p.chromium.launch_persistent_context(
        user_data_dir=str(user_data_dir / name.split()[0].lower()),
        headless=True, channel="chrome",
        args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        locale="en-US", timezone_id="America/Los_Angeles",
        viewport={"width": 1440, "height": 900},
    )
    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    status, title, sample = "ok", "", ""
    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(8000)
        title = await page.title()
        body = (await page.text_content("body") or "")
        sample = body[:200].replace("\n", " ")
        if any(k in body.lower() for k in
               ["captcha", "are you a bot", "what is a bot", "human side", "robot",
                "access denied", "verify", "press & hold"]):
            status = "BLOCKED"
        elif "$" in body or "¥" in body or "CN¥" in body or "USD" in body:
            status = "OK (prices visible)"
        else:
            status = "no price markers"
    except Exception as e:
        status = f"ERROR: {type(e).__name__}: {str(e)[:60]}"
    print(f"\n[{name}]")
    print(f"  status: {status}")
    print(f"  title : {title!r}")
    print(f"  sample: {sample[:140]}")
    await ctx.close()


async def main():
    async with Stealth().use_async(async_playwright()) as p:
        # 串行跑,避免互相干扰
        for name, url in SITES:
            await probe_one(p, name, url)


if __name__ == "__main__":
    asyncio.run(main())
