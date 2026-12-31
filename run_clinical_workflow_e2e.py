import asyncio
import os
import sys
from playwright.async_api import async_playwright

async def run():
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
        context = await browser.new_context(viewport={'width': 1280, 'height': 900})
        page = await context.new_page()

        console_errors = []
        network_failures = []
        page.on('console', lambda msg: console_errors.append(f'[{msg.type}] {msg.text}') if msg.type in ['error', 'warning'] else None)
        page.on('requestfailed', lambda req: network_failures.append(f'{req.method} {req.url}: {req.failure}'))

        print('=== 1. Clinician Login ===')
        await page.goto('http://localhost:5173/login')
        inputs = await page.query_selector_all('input')
        await inputs[0].fill('clinician_e2e@example.org')
        await inputs[1].fill('ClinicianTestPass123!')
        await page.click('button[type=submit]')
        await page.wait_for_timeout(2000)
        print('Logged in successfully. URL:', page.url)

        print('=== 2. Upload Synthetic PDF ===')
        ref_input = await page.query_selector("input:not([type='file'])")
        await ref_input.fill("E2E-PATIENT-8888")
        file_input = await page.query_selector("input[type='file']")
        pdf_path = os.path.abspath("smoke_test_fixture.pdf")
        await file_input.set_input_files(pdf_path)
        await page.screenshot(path='test_artifacts/screenshots/06_upload_form_filled.png')
        await page.click("button[type='submit']")

        # Wait for navigation to /uploads/...
        await page.wait_for_url(lambda u: "/uploads/" in u, timeout=20000)
        print('Navigated to upload detail:', page.url)
        await page.screenshot(path='test_artifacts/screenshots/07_upload_detail_initial.png')

        print('=== 3. Awaiting Processing Pipeline ===')
        # Poll for pipeline completion or awaiting clinician review
        t0 = asyncio.get_event_loop().time()
        settled = False
        while asyncio.get_event_loop().time() - t0 < 60:
            content = await page.inner_text('body')
            if 'Awaiting clinician review' in content or 'approved' in content.lower():
                settled = True
                break
            await asyncio.sleep(2)
        print('Pipeline settled in status panel:', settled)
        await page.screenshot(path='test_artifacts/screenshots/08_upload_detail_settled.png')

        # Check multimodal result cards
        content = await page.inner_text('body')
        has_cards = 'ECG result' in content and 'CTMT result' in content and 'Combined result' in content
        print('Multimodal cards (ECG, CTMT, Combined) rendered:', has_cards)
        has_predictions_disabled = 'PREDICTIONS DISABLED' in content
        print('Predictions disabled policy gate badge displayed:', has_predictions_disabled)

        print('=== 4. Synthetic Demo Mode Toggle ===')
        demo_btn = await page.query_selector("button:has-text('Preview with Synthetic Demo Data')")
        if demo_btn:
            await demo_btn.click()
            await page.wait_for_timeout(2000)
            demo_text = await page.inner_text('body')
            print('Synthetic banner present:', 'synthetic' in demo_text.lower())
            await page.screenshot(path='test_artifacts/screenshots/09_synthetic_demo_mode.png')
            exit_demo_btn = await page.query_selector("button:has-text('Exit Synthetic Demo Mode')")
            if exit_demo_btn:
                await exit_demo_btn.click()
                await page.wait_for_timeout(1000)
                print('Exited synthetic demo mode cleanly.')

        print('=== 5. Review Queue & Approval Flow ===')
        await page.click("header nav a:has-text('Review queue')")
        await page.wait_for_timeout(2000)
        print('Navigated to review queue. URL:', page.url)
        await page.screenshot(path='test_artifacts/screenshots/10_review_queue.png')

        review_link = await page.query_selector("a[href^='/review/']")
        if review_link:
            await review_link.click()
            await page.wait_for_timeout(2000)
            print('Navigated to review detail page:', page.url)
            await page.screenshot(path='test_artifacts/screenshots/11_report_review_page.png')

            # Verify approval button disabled before attestation checkbox
            checkbox = await page.query_selector("input[type='checkbox']")
            approve_btn = await page.query_selector("button:has-text('Approve as written')")
            if approve_btn and checkbox:
                is_disabled_initially = await approve_btn.is_disabled()
                print('Approve button disabled before attestation:', is_disabled_initially)

                await checkbox.check()
                await page.wait_for_timeout(500)
                is_disabled_after = await approve_btn.is_disabled()
                print('Approve button enabled after attestation:', not is_disabled_after)

                await approve_btn.click()
                await page.wait_for_timeout(3000)
                print('Post approval URL (returned to queue):', page.url)
                await page.screenshot(path='test_artifacts/screenshots/12_post_approval_queue.png')

        print('=== 6. ECG Viewer Page ===')
        await page.click("header nav a:has-text('ECG Viewer')")
        await page.wait_for_timeout(2000)
        print('ECG Viewer URL:', page.url)
        await page.screenshot(path='test_artifacts/screenshots/13_ecg_viewer_page.png')

        print('=== 7. Dashboard Metrics Page ===')
        await page.click("header nav a:has-text('Dashboard')")
        await page.wait_for_timeout(2000)
        print('Dashboard URL:', page.url)
        await page.screenshot(path='test_artifacts/screenshots/14_dashboard_metrics.png')

        print('=== 8. Responsive Layout Test (Mobile Viewport) ===')
        await page.set_viewport_size({'width': 375, 'height': 667})
        await page.wait_for_timeout(1000)
        await page.screenshot(path='test_artifacts/screenshots/15_mobile_viewport.png')

        await browser.close()
        print('Console errors/warnings count:', len(console_errors))
        print('Network failures count:', len(network_failures))

if __name__ == '__main__':
    asyncio.run(run())
