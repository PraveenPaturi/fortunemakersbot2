from playwright.async_api import Page

from .base import Site, SiteError

POPUP_CLOSERS = [
    ".el-message-box__btns button:visible",  # "Important Announcement" -> OK
    "button:visible:has(span:text-is('OK'))",
    ".el-dialog__headerbtn:visible",  # flyer / video popups -> X
    ".el-dialog__close:visible",
    "div:has(> button:has-text('Download')) > button:first-child",  # flyer/video popup X
]


class GameVault(Site):
    """Game Vault: different layout. Load/redeem only; report pages not mapped yet."""

    async def _dismiss_popups(self, page: Page, wait_first: bool = False) -> None:
        # Buttons here animate constantly, so Playwright never sees them as "stable" and clicks time out.
        await page.add_style_tag(content="*,*::before,*::after{animation:none!important;transition:none!important}")
        if wait_first:  # popups appear a moment after the page loads
            try:
                await page.locator(POPUP_CLOSERS[0]).first.wait_for(timeout=5000)
            except Exception:
                pass
        for _ in range(6):
            closed = False
            for sel in POPUP_CLOSERS:
                btn = page.locator(sel).first
                if await btn.count():
                    try:
                        await btn.click(force=True, timeout=2000)
                        closed = True
                        await page.wait_for_timeout(1200)
                    except Exception:
                        pass
            if not closed:
                return

    async def find_account(self, page: Page, name: str) -> None:
        s = self.selectors
        target = self.url.rstrip("/").rsplit("/", 1)[0] + "/userManagement"
        for attempt in range(3):  # the site sometimes serves a blank page; reloading fixes it
            await page.goto(target, wait_until="commit", timeout=60000)
            try:
                await page.wait_for_selector(s.search_input, timeout=20000)
                break
            except Exception:
                if attempt == 2:
                    raise SiteError("Game Vault page did not load (blank page); try again")
        await self._dismiss_popups(page, wait_first=True)
        await page.locator(s.search_input).first.fill(name)
        rows = page.locator(s.rows).filter(has_text=name)
        # Right after load the list can come back empty ("No Data", Balance 0); searching again fixes it.
        for _ in range(3):
            await page.locator(s.search_button).first.click(force=True)
            try:
                await rows.first.wait_for(timeout=8000)
                break
            except Exception:
                await self._dismiss_popups(page)
        await self._dismiss_popups(page)
        count = await rows.count()
        if count == 0:
            raise SiteError(f"No account matching '{name}'")
        if count > 1:
            raise SiteError(f"{count} accounts match '{name}'; use the exact name")
        await rows.first.locator(s.editor_button).first.click(force=True)
        await page.wait_for_timeout(1000)

    async def _submit(self, page: Page, option: str, amount: str) -> None:
        # Popups can pop up again at any time and cover the Recharge/Redeem buttons.
        await page.wait_for_timeout(1500)
        await self._dismiss_popups(page)
        await super()._submit(page, option, amount)
