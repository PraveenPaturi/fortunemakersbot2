"""One-time manual login: python login.py <site>. You solve the CAPTCHA; the session is saved for the bot."""
import asyncio
import os
import sys

from dotenv import load_dotenv
from playwright.async_api import async_playwright

from sites import SITES

load_dotenv()


async def main(key: str) -> None:
    site = SITES[key]
    os.makedirs("state", exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()
        await page.goto(site.url)
        print("Log in in the browser (enter the CAPTCHA yourself). Waiting...")
        await page.wait_for_url(lambda u: "login" not in u.lower(), timeout=300_000)
        await context.storage_state(path=site.state_file)
        print(f"Saved {site.state_file}")
        await browser.close()


asyncio.run(main(sys.argv[1].lower()))
