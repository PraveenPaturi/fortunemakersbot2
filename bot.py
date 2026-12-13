import asyncio
import datetime
import os
import re
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from playwright.async_api import async_playwright
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from auth import cancel, is_pending, session_active, start_login, submit_code
from report import build_report
from sites import SITES, SiteError, launch_browser

load_dotenv()

ALLOWED = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}
# Optional: only accept commands from these chats (e.g. your group). Empty = any chat.
ALLOWED_CHATS = {int(x) for x in os.getenv("ALLOWED_CHAT_IDS", "").replace(" ", "").split(",") if x}
REPORT_CHAT_ID = os.getenv("REPORT_CHAT_ID")  # group for the 9 PM report; default: each allowed user
HEADLESS = os.getenv("HEADLESS", "1") != "0"
lock = asyncio.Lock()  # jobs run one at a time

USAGE = "Usage: load|redeem <amount> <site> <name>\nExample: load 2 juwa Praveen\nSites: " + ", ".join(SITES)
CMD = re.compile(r"^(load|redeem)\s+(\d+(?:\.\d+)?)\s+(\S+)\s+(.+)$", re.I)
CODE = re.compile(r"^\d{3,8}$")
os.makedirs("state", exist_ok=True)


def authorized(update: Update) -> bool:
    """Everyone in an ALLOWED_CHAT_IDS group is allowed; elsewhere (private chat) only ALLOWED_USER_IDS."""
    if update.effective_chat.id in ALLOWED_CHATS:
        return True
    return update.effective_user.id in ALLOWED


async def send_captcha(update: Update, site_key: str, png: bytes, note: str) -> None:
    await update.effective_message.reply_photo(
        png, caption=f"{note}\nReply with the code: /{site_key} code 1234 (or just the digits)."
    )


async def finish_login(update: Update, site_key: str, code: str) -> None:
    msg = update.effective_message
    ok, png = await submit_code(site_key, code)
    if ok:
        await msg.reply_text(f"{site_key}: logged in, session saved.")
    else:
        await send_captcha(update, site_key, png, "Login failed (wrong code?). New CAPTCHA:")


async def site_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/<site> status | /<site> code <digits> | /<site> cancel"""
    if not authorized(update):
        return
    msg = update.effective_message
    site_key = msg.text.split()[0].lstrip("/").split("@")[0].lower()
    args = context.args or ["status"]
    try:
        if args[0] == "code" and len(args) > 1:
            if not is_pending(site_key):
                await msg.reply_text(f"No login in progress. Send /{site_key} status")
                return
            await finish_login(update, site_key, args[1])
        elif args[0] == "cancel":
            await cancel(site_key)
            await msg.reply_text("Login cancelled.")
        elif args[0] == "report":
            await msg.reply_text("Pulling report...")
            await msg.reply_text(await report_text(site_key))
        elif args[0] == "status":
            if is_pending(site_key):
                await msg.reply_text(f"Waiting for the code: /{site_key} code 1234")
                return
            await msg.reply_text("Checking...")
            async with lock:
                active = await session_active(site_key, HEADLESS)
                if active:
                    await msg.reply_text(f"{site_key}: logged in, session active.")
                    return
                png = await start_login(site_key, HEADLESS)
            await send_captcha(update, site_key, png, f"{site_key}: session not active.")
        else:
            await msg.reply_text(f"Usage: /{site_key} status | /{site_key} report | /{site_key} code 1234 | /{site_key} cancel")
    except Exception as e:
        await msg.reply_text(f"Error: {type(e).__name__}: {str(e)[:300]}")


async def run_job(action: str, amount: str, name: str, site_key: str) -> None:
    site = SITES[site_key]
    async with async_playwright() as p:
        browser = await launch_browser(p, HEADLESS)
        if not os.path.exists(site.state_file):
            await browser.close()
            raise SiteError(f"No session. Send /{site_key} status")
        context = await site.new_context(browser)
        page = await context.new_page()
        try:
            await site.run(page, action, amount, name)
        except Exception:
            await page.screenshot(path="error.png")
            raise
        finally:
            await browser.close()


async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    uid = update.effective_user.id
    text = (msg.text or "").strip()
    m = CMD.match(text)
    if not authorized(update):
        # Not our group and not an allowed user: stay silent, except for a private chat trying a command.
        if m and update.effective_chat.type == "private":
            await msg.reply_text(f"Not authorized. Your ID: {uid}")
        return
    if not m:
        pending = [k for k in SITES if is_pending(k)]
        if pending and CODE.match(text):
            try:
                await finish_login(update, pending[0], text)
            except Exception as e:
                await msg.reply_text(f"Error: {type(e).__name__}: {str(e)[:300]}")
            return
        if text.lower().startswith(("load", "redeem")):  # looks like a command attempt, not chatter
            await msg.reply_text(USAGE)
        return
    action, amount, site_key, name = m.group(1).lower(), m.group(2), m.group(3).lower(), m.group(4).strip()
    if site_key not in SITES:
        await msg.reply_text(f"Unknown site '{site_key}'.\n{USAGE}")
        return
    await msg.reply_text("Queued..." if lock.locked() else "Working...")
    async with lock:
        try:
            await asyncio.wait_for(run_job(action, amount, name, site_key), timeout=240)
            await msg.reply_text(f"Done: {action} {amount} for {name} on {site_key}")
        except asyncio.TimeoutError:
            await msg.reply_text(f"Timed out after 4 minutes: {action} {amount} {name} on {site_key}. Check the site manually.")
        except SiteError as e:
            await msg.reply_text(f"Failed: {e}")
        except Exception as e:
            await msg.reply_text(f"Error: {type(e).__name__}: {str(e)[:300]}\n(see error.png)")


async def report_text(site_key: str) -> str:
    async with lock:
        try:
            return await build_report(site_key, HEADLESS)
        except SiteError as e:
            return f"{site_key} report failed: {e}"
        except Exception as e:
            return f"{site_key} report error: {type(e).__name__}: {str(e)[:300]}"


async def daily_report(context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in [k for k in SITES if SITES[k].supports_reports]:
        text = await report_text(key)
        for chat_id in ([REPORT_CHAT_ID] if REPORT_CHAT_ID else ALLOWED):
            await context.bot.send_message(chat_id, text)


async def id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        f"Chat ID: {update.effective_chat.id}\nYour ID: {update.effective_user.id}"
    )


async def report_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    for key in [k for k in SITES if SITES[k].supports_reports]:
        await update.effective_message.reply_text(await report_text(key))


def main() -> None:
    app = Application.builder().token(os.environ["TELEGRAM_TOKEN"]).build()
    app.add_handler(CommandHandler("id", id_cmd))
    app.add_handler(CommandHandler("report", report_cmd))
    for key in SITES:
        app.add_handler(CommandHandler(key, site_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle))
    app.job_queue.run_daily(daily_report, datetime.time(21, 0, tzinfo=ZoneInfo("Asia/Kolkata")))
    app.run_polling()


if __name__ == "__main__":
    main()
