// Browser end-to-end test of the PRODUCTION frontend bundle behind the production nginx (CSP + security headers) talking to a
// running production-mode API and Celery worker. Not part of `npm test` (needs the full stack):
//   E2E_BASE_URL=https://host:8443  E2E_API_ORIGIN=http://host:8000  E2E_USER=...  SMOKE_CLINICIAN_PASSWORD=...  E2E_PDF=smoke.pdf
//   [CHROME_BIN=/usr/bin/google-chrome]   (otherwise the Chromium bundled by @sparticuz/chromium is used)
// E2E_PDF can be produced with:  python backend/scripts/smoke_test.py --write-pdf smoke.pdf  (or any multi-page PDF)
import chromium from "@sparticuz/chromium"; import puppeteer from "puppeteer-core"; import fs from "fs";
const BASE = process.env.E2E_BASE_URL ?? "https://127.0.0.1:8443", API = process.env.E2E_API_ORIGIN ?? "http://127.0.0.1:8000";
const USER = process.env.E2E_USER ?? "smoke-clinician@example.org", PASS = process.env.SMOKE_CLINICIAN_PASSWORD;
const PDF = process.env.E2E_PDF ?? "/tmp/e2e/smoke.pdf", OUT = process.env.E2E_OUT ?? "/tmp/e2e";
if (!PASS) { console.error("SMOKE_CLINICIAN_PASSWORD is required"); process.exit(2); }
const results = [], consoleErrors = [], foreign = [];
const ok = (name, pass, detail = "") => { results.push({ name, pass: !!pass, detail }); console.log((pass ? "PASS " : "FAIL ") + name + (detail ? "  -- " + detail : "")); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const browser = await puppeteer.launch({ executablePath: process.env.CHROME_BIN ?? await chromium.executablePath(), headless: process.env.CHROME_BIN ? true : "shell", args: process.env.CHROME_BIN ? ["--no-sandbox", "--ignore-certificate-errors"] : [...chromium.args, "--no-sandbox", "--ignore-certificate-errors"] });
const page = await browser.newPage(); await page.setViewport({ width: 1280, height: 900 });
await page.evaluateOnNewDocument(() => { window.__csp = []; document.addEventListener("securitypolicyviolation", (e) => window.__csp.push(`${e.violatedDirective} ${e.blockedURI}`)); });
page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text().slice(0, 200)); });
page.on("pageerror", (e) => consoleErrors.push("pageerror: " + String(e).slice(0, 200)));
page.on("request", (r) => { const u = r.url(); if (!u.startsWith(BASE) && !u.startsWith(API) && !u.startsWith("blob:") && !u.startsWith("data:")) foreign.push(u); });
const text = () => page.evaluate(() => document.body.innerText);
const waitText = async (re, ms = 30000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (re.test(await text())) return true; await sleep(400); } return false; };
const clickByText = async (sel, re) => page.evaluate((sel, src) => { const el = [...document.querySelectorAll(sel)].find((e) => new RegExp(src, "i").test(e.textContent)); if (el) { el.click(); return true; } return false; }, sel, re.source);
const links = () => page.evaluate(() => [...document.querySelectorAll("header nav a")].map((a) => a.textContent));
try {
  // 1 login
  await page.goto(BASE + "/login", { waitUntil: "networkidle0" });
  const inputs = await page.$$("form input"); await inputs[0].type(USER); await inputs[1].type(PASS); await page.click("form button[type=submit]");
  ok("login through the production bundle (cross-origin API call, CORS + CSP)", await waitText(/Hospital reference key/, 20000));
  ok("clinician navigation incl. Phase 5 ECG Viewer", JSON.stringify(await links()) === JSON.stringify(["Upload", "Review queue", "ECG Viewer", "Dashboard"]), JSON.stringify(await links()));
  // 2 upload
  await (await page.$("form input:not([type=file])")).type("E2E-REF-0001");
  await (await page.$("input[type=file]")).uploadFile(PDF); await page.click("form button[type=submit]");
  ok("upload navigates to the upload detail route", await page.waitForFunction(() => location.pathname.startsWith("/uploads/"), { timeout: 30000 }).then(() => true, () => false), page.url());
  // 3 processing status panel settles
  ok("processing status panel reaches 'Awaiting clinician review'", await waitText(/Awaiting clinician review/, 150000));
  // 4 three result cards
  await waitText(/Multimodal Classification Results/, 20000); await waitText(/PATIENT: E2E-REF-0001/i, 30000); const t = await text();
  ok("three multimodal result cards (ECG / CTMT / Combined)", /ECG result/i.test(t) && /CTMT result/i.test(t) && /Combined result/i.test(t));
  ok("real card data bound to the upload (patient ref + report id)", /PATIENT: E2E-REF-0001/i.test(t) && /REPORT: /i.test(t));
  await waitText(/PREDICTIONS DISABLED/i, 30000); const t2 = await text(); const nDis = (t2.match(/PREDICTIONS DISABLED/gi) || []).length, nWith = (t2.match(/Withheld by policy gate/gi) || []).length, nBars = (await page.$$("[role=progressbar]")).length;
  console.log("   card headers:", JSON.stringify([...t2.matchAll(/(ECG result|CTMT result|Combined result)\n+([^\n]+)/g)].map((m) => m[1] + " => " + m[2])));
  ok("predictions stay disabled: policy gate shown on all 3 cards, nothing predicted, no probability bars", nDis >= 3 && nWith >= 3 && nBars === 0, `disabled=${nDis} withheld=${nWith} bars=${nBars}`);
  ok("PDF page analysis lists the 3 pages", /Page 1/.test(t) && /Page 2/.test(t) && /Page 3/.test(t));
  await clickByText("button", /^Page 1/); await sleep(2500);
  const imgs = await page.evaluate(() => [...document.images].map((i) => ({ s: i.src.slice(0, 5), w: i.naturalWidth })));
  ok("page previews load as blob: images under the CSP", imgs.some((i) => i.s === "blob:" && i.w > 0), JSON.stringify(imgs.slice(0, 3)));
  // 5 synthetic demo
  ok("synthetic demo toggle works", await clickByText("button", /Preview with Synthetic Demo Data/) && await waitText(/synthetic/i, 10000) && await waitText(/Exit Synthetic Demo Mode/, 10000));
  ok("demo mode hides the real-upload status panel", (await page.$("[aria-label='Processing status']")) === null);
  await clickByText("button", /Exit Synthetic Demo Mode/); await waitText(/Awaiting clinician review/, 10000);
  // 6 review + approval
  await clickByText("header nav a", /Review queue/); ok("review queue lists the draft", await waitText(/Review queue/, 15000) && await page.waitForSelector("a[href^='/review/']", { timeout: 15000 }).then(() => true, () => false));
  await page.click("a[href^='/review/']"); ok("review page loads with the no-automated-findings notice", await waitText(/No automated clinical findings/, 15000));
  const disabledBefore = await page.evaluate(() => [...document.querySelectorAll("button")].filter((b) => /approve as written/i.test(b.textContent)).map((b) => b.disabled));
  await page.click("input[type=checkbox]"); await clickByText("button", /Approve as written/);
  ok("approval is gated by attestation, then succeeds and returns to the queue", disabledBefore[0] === true && await page.waitForFunction(() => location.pathname === "/review-queue", { timeout: 15000 }).then(() => true, () => false));
  const tok = await page.evaluate(() => sessionStorage.getItem("ecgctmt.access_token"));
  const q = await page.evaluate(async (api, tok) => (await (await fetch(api + "/api/v1/review-queue/items?limit=5", { headers: { Authorization: "Bearer " + tok } })).json()), API, tok);
  ok("approved draft left the pending queue (server-side state)", Array.isArray(q.items) && q.items.length === 0, "pending items: " + q.items?.length);
  // 7 other routes + logout
  await clickByText("header nav a", /ECG Viewer/); ok("ECG Viewer route renders", await page.waitForSelector("h1", { timeout: 10000 }).then(() => true, () => false) && /ECG/i.test(await text()));
  await clickByText("header nav a", /Dashboard/); ok("dashboard renders real metrics", await waitText(/Dashboard/, 10000) && !/NaN|undefined/.test(await text()));
  await clickByText("button", /Sign out/); ok("sign out returns to /login and clears the token", await page.waitForFunction(() => location.pathname === "/login", { timeout: 10000 }).then(() => true, () => false) && (await page.evaluate(() => sessionStorage.getItem("ecgctmt.access_token"))) === null);
  const csp = await page.evaluate(() => window.__csp);
  ok("zero CSP violations during the whole session", csp.length === 0, JSON.stringify(csp));
  ok("no requests to any foreign origin", foreign.length === 0, JSON.stringify(foreign));
  ok("no console errors / page errors", consoleErrors.length === 0, JSON.stringify(consoleErrors.slice(0, 3)));
} catch (e) { ok("script completed", false, String(e).slice(0, 300)); await page.screenshot({ path: `${OUT}/fail.png` }).catch(() => {}); }
await browser.close();
fs.writeFileSync(`${OUT}/results.json`, JSON.stringify(results, null, 1));
console.log(`\n${results.filter((r) => r.pass).length}/${results.length} passed`);
process.exit(results.every((r) => r.pass) ? 0 : 1);
