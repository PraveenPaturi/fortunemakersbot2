import asyncio

from playwright.async_api import Frame, Page

from .base import Site, SiteError


class Milkyway(Site):
    """Milkyway (ASP.NET, iframes). Load/redeem only; no reports."""

    @property
    def home_url(self) -> str:
        return self.url.rstrip("/") + "/Store.aspx"

    async def check_session(self, page: Page) -> None:
        await page.goto(self.home_url, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(2500)
        if "store.aspx" not in page.url.lower():  # logged-out users are sent back to the login page
            raise SiteError(f"Session expired. Send /{self.key} status")

    @staticmethod
    async def _frame(page: Page, part: str, timeout: float = 20) -> Frame:
        for _ in range(int(timeout * 4)):
            for fr in page.frames:
                if part in fr.url:
                    return fr
            await asyncio.sleep(0.25)
        raise SiteError(f"Milkyway page did not load ({part})")

    async def run(self, page: Page, action: str, amount: str, name: str) -> None:
        await self.check_session(page)

        # 1. User Management list (loads by default) -> search
        users = await self._frame(page, "AccountsList")
        await users.wait_for_selector("#txtSearch", timeout=20000)
        await users.fill("#txtSearch", name)
        await users.locator("a.btn13").first.click()
        await page.wait_for_timeout(3000)
        users = await self._frame(page, "AccountsList")
        rows = users.locator("#item tr").filter(has_text=name)
        count = await rows.count()
        if count == 0:
            raise SiteError(f"No account matching '{name}'")
        if count > 1:
            raise SiteError(f"{count} accounts match '{name}'; use the exact name")

        # 2. Update (selects the row and shows the Recharge/Redeem buttons)
        await rows.first.get_by_text("Update", exact=True).first.click()
        await page.wait_for_timeout(1500)
        button = "Recharge" if action == "load" else "Redeem"
        await users.get_by_text(button, exact=True).first.click()

        # 3. Dialog (its own iframe): amount, then the action button
        dialog = await self._frame(page, "GrantTreasure" if action == "load" else "ChangeTreasure")
        amount_box = dialog.locator("input[type=text]:not([disabled])").first
        await amount_box.wait_for(timeout=15000)
        await amount_box.fill(amount)
        await dialog.locator("input[type=button], input[type=submit], button").first.click()

        # 4. Result message box on the main page (its OK button is not a <button> tag)
        ok = page.get_by_role("button", name="OK", exact=True).first
        try:
            await ok.wait_for(state="visible", timeout=20000)
        except Exception:
            raise SiteError("No confirmation from site; check manually")
        text = (await ok.locator("xpath=preceding::p[1]").inner_text()).strip()
        if "success" not in text.lower():
            raise SiteError(text)
