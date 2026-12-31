import asyncio
import os
from playwright.async_api import async_playwright

async def run():
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
        context = await browser.new_context(viewport={'width': 1280, 'height': 800})
        page = await context.new_page()

        # Admin login
        await page.goto('http://localhost:5173/login')
        inputs = await page.query_selector_all('input')
        await inputs[0].fill('admin_e2e@example.org')
        await inputs[1].fill('AdminTestPass123!')
        await page.click('button[type=submit]')
        await page.wait_for_timeout(2000)
        admin_links = await page.evaluate("() => Array.from(document.querySelectorAll('header nav a')).map(a => a.textContent.trim())")
        print('Admin nav links:', admin_links)
        await page.screenshot(path='test_artifacts/screenshots/04_admin_dashboard.png')

        # Logout
        signout_btn = await page.query_selector("button:has-text('Sign out')")
        if signout_btn:
            await signout_btn.click()
        await page.wait_for_timeout(1000)
        print('Logged out, URL is:', page.url)

        # Viewer login
        inputs = await page.query_selector_all('input')
        await inputs[0].fill('viewer_e2e@example.org')
        await inputs[1].fill('ViewerTestPass123!')
        await page.click('button[type=submit]')
        await page.wait_for_timeout(2000)
        viewer_links = await page.evaluate("() => Array.from(document.querySelectorAll('header nav a')).map(a => a.textContent.trim())")
        print('Viewer nav links:', viewer_links)
        await page.screenshot(path='test_artifacts/screenshots/05_viewer_dashboard.png')

        await browser.close()

if __name__ == '__main__':
    asyncio.run(run())
