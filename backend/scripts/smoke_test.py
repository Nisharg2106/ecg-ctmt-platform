"""End-to-end smoke test against a RUNNING stack (e.g. `docker compose up`). Synthetic data only; stdlib + Pillow.

  python scripts/smoke_test.py --base-url http://localhost:8000 \
      --clinician-user clin@example.org --admin-user admin@example.org      (passwords from SMOKE_CLINICIAN_PASSWORD / SMOKE_ADMIN_PASSWORD)

It checks the behaviours this project promises, not just "200 OK": liveness/readiness, auth, a multi-page PDF becoming exactly ONE
reviewable draft with original page numbers, page previews that are not cacheable, the clinician hard gate (a second decision is
refused), audit events, no clinical predictions, and a corrupt PDF being rejected cleanly. Exit code 1 on any failure.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

API = "/api/v1"
EXPECTED_STEPS = 12   # number of steps in run(); a run that stops early must never look like a pass
SETTLED = {"awaiting_clinician_review", "approved", "rejected_by_clinician", "rejected", "failed", "no_reviewable_content"}


class Failure(AssertionError):
    pass


def check(cond: bool, message: str) -> None:
    if not cond:
        raise Failure(message)


# ----------------------------------------------------------------------------- tiny HTTP client
class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")

    def call(self, method: str, path: str, *, token: str | None = None, data: bytes | None = None, headers: dict | None = None):
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=dict(headers or {}))
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (operator-supplied URL)
                return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()   # header names are case-insensitive
        except urllib.error.HTTPError as e:
            return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()

    def json(self, method: str, path: str, **kw):
        status, headers, body = self.call(method, path, **kw)
        try:
            parsed = json.loads(body) if body else None
        except ValueError:
            parsed = None
        return status, headers, parsed

    def login(self, user: str, password: str) -> tuple[int, str | None]:
        body = urllib.parse.urlencode({"username": user, "password": password}).encode()
        status, _, parsed = self.json("POST", f"{API}/auth/login", data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
        return status, (parsed or {}).get("access_token")


def multipart(fields: dict[str, str], filename: str, content: bytes, ctype: str = "application/pdf") -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = io.BytesIO()
    for k, v in fields.items():
        out.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    out.write(f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'.encode())
    out.write(content + f"\r\n--{boundary}--\r\n".encode())
    return out.getvalue(), f"multipart/form-data; boundary={boundary}"


def synthetic_pdf() -> bytes:
    """3 pages: resting-ECG-like text, CTMT stage-like text, unrelated X-ray report text (invented, non-clinical)."""
    from PIL import Image, ImageDraw, ImageFont

    # Each page needs enough legible text for the pipeline's orientation check (>= 12 confidently read words), otherwise
    # the page is - correctly - held back as "orientation_unreliable"; and it must not be near-blank, or the image-quality
    # gate rejects it. Text below is invented and non-clinical.
    ecg = ["Resting ECG 12 lead", "Heart Rate 72 bpm", "QRS 90 ms   QT 400 ms   PR 160 ms", "25 mm/s   10 mm/mV",
           "Sinus rhythm normal axis", "Patient identifier withheld synthetic record", "Recorded at rest supine position",
           "Interpretation requires clinician review", "Lead placement standard twelve lead",
           "Paper speed twenty five millimetres per second"]
    ctmt = ["Test Report", "Protocol: Bruce", "Stage: Standing", "Linked Median", "Speed 25 mm/s   Filter 35 Hz",
            "Median beat capture during standing stage", "Patient identifier withheld synthetic record",
            "Recording made with standard electrodes", "Interpretation requires clinician review",
            "Report generated for software testing only"]
    other = ["Radiology Report", "X-RAY CHEST PA VIEW", "Lungs are clear", "Heart size is normal",
             "No pleural effusion or pneumothorax seen", "Patient identifier withheld synthetic record",
             "Bony thorax appears intact", "Report generated for software testing only",
             "Findings reviewed by the reporting radiologist", "No acute cardiopulmonary abnormality"]
    pages = []
    for lines in (ecg, ctmt, other):
        img = Image.new("L", (850, 1100), 255)
        d, f = ImageDraw.Draw(img), ImageFont.load_default(size=30)
        # ECG-paper-like millimetre grid. A near-blank white page is (correctly) rejected by the image-quality gate as
        # overexposed/blurry, so the fixture must look like real scanned chart paper to reach the draft-report stage.
        for x in range(0, 850, 8):
            d.line([(x, 0), (x, 1100)], fill=240 if x % 40 else 180, width=1)
        for y in range(0, 1100, 8):
            d.line([(0, y), (850, y)], fill=240 if y % 40 else 180, width=1)
        for i, ln in enumerate(lines):
            d.text((40, 40 + i * 46), ln, fill=0, font=f)
        pages.append(img.convert("RGB"))
    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:], resolution=100)
    return buf.getvalue()


# ----------------------------------------------------------------------------- scenario
def run(base: str, clinician: tuple[str, str], admin: tuple[str, str], timeout_s: int = 300, log=print) -> list[tuple[str, str]]:
    c = Client(base)
    results: list[tuple[str, str]] = []

    def step(name: str, fn):
        try:
            fn()
            results.append((name, "PASS"))
            log(f"PASS  {name}")
        except Failure as e:
            results.append((name, f"FAIL: {e}"))
            log(f"FAIL  {name}: {e}")
            raise

    state: dict = {}
    try:
        def liveness():
            s, h, b = c.json("GET", "/healthz")
            check(s == 200 and b == {"status": "ok"}, f"/healthz returned {s} {b}")
            check(h.get("x-content-type-options", "").lower() == "nosniff", "security header X-Content-Type-Options missing")
        step("liveness + security headers", liveness)

        def readiness():
            s, _, b = c.json("GET", "/readyz")
            check(s == 200 and b and b["status"] in ("ready", "degraded"), f"/readyz returned {s} {b}")
            db = next((x for x in b["checks"] if x["name"] == "database"), None)
            check(db is not None and db["ok"], "database readiness check is not ok")
            check("postgresql" not in json.dumps(b).lower(), "readiness response leaks connection details")
        step("readiness (database reachable)", readiness)

        def auth():
            check(c.login(clinician[0], "definitely-wrong-password")[0] == 401, "wrong password was not rejected with 401")
            s, tok = c.login(*clinician)
            check(s == 200 and tok, f"clinician login failed ({s})")
            state["tok"] = tok
            check(c.json("GET", f"{API}/review-queue/items")[0] == 401, "unauthenticated request was not rejected")
        step("authentication", auth)

        def upload():
            body, ctype = multipart({"hospital_reference_key": f"SMOKE-{uuid.uuid4().hex[:8]}"}, "synthetic.pdf", synthetic_pdf())
            s, _, b = c.json("POST", f"{API}/uploads", token=state["tok"], data=body, headers={"Content-Type": ctype})
            check(s == 201 and b and b.get("pdf_jobs_enqueued") == 1, f"upload returned {s} {b}")
            state["upload"] = b["upload_id"]
        step("PDF upload accepted", upload)

        def processing():
            deadline, last = time.time() + timeout_s, None
            while time.time() < deadline:
                s, _, b = c.json("GET", f"{API}/uploads/{state['upload']}/processing-status", token=state["tok"])
                check(s == 200, f"processing-status returned {s}")
                last = b
                if b["overall_state"] in SETTLED:
                    break
                time.sleep(3)
            check(last is not None and last["overall_state"] == "awaiting_clinician_review",
                  f"upload did not reach awaiting_clinician_review within {timeout_s}s (last state: {last and last['overall_state']}, jobs: {last and last['pdf_jobs']})")
            check(last["clinical_predictions_enabled"] is False, "clinical predictions are enabled")
            state["draft"] = last["draft_report_id"]
        step("pipeline settles into one reviewable draft", processing)

        def manifest():
            s, _, b = c.json("GET", f"{API}/uploads/{state['upload']}/pdf-manifests", token=state["tok"])
            check(s == 200 and len(b) == 1 and b[0]["status"] == "completed", f"manifest not completed: {s}")
            pages = b[0]["pages"]
            check([p["page_number"] for p in pages] == [1, 2, 3], "original page numbers were not preserved")
            check(all(p["confidence_calibrated"] is False for p in pages), "a page claims a calibrated confidence")
            state["types"] = [p["page_type"] for p in pages]
            state["job"] = b[0]["job_id"]
        step("manifest keeps original page numbers", manifest)

        def one_draft():
            s, _, b = c.json("GET", f"{API}/review-queue/items?limit=100", token=state["tok"])
            check(s == 200, f"review queue returned {s}")
            mine = [i for i in b["items"] if i["upload_id"] == state["upload"]]
            check(len(mine) == 1, f"expected exactly 1 draft for the upload, found {len(mine)}")
            s, _, d = c.json("GET", f"{API}/draft-reports/{state['draft']}", token=state["tok"])
            check(s == 200 and d["status"] == "pending_review", "draft is not pending_review")
            check(d["narrative_text"].startswith("[Templated draft"), "draft text is not the labelled template")
            check(d["clinical_predictions_enabled"] is False, "detail claims predictions are enabled")
        step("exactly one pending draft per upload", one_draft)

        def preview():
            s, h, body = c.call("GET", f"{API}/uploads/{state['upload']}/pdf-manifests/{state['job']}/pages/1/preview", token=state["tok"])
            check(s == 200 and body[:2] == b"\xff\xd8", f"preview returned {s} (not a JPEG)")
            check("no-store" in h.get("cache-control", ""), "page preview is cacheable")
        step("page preview is an uncached image", preview)

        def hard_gate():
            ok = c.json("POST", f"{API}/draft-reports/{state['draft']}/review", token=state["tok"],
                        data=json.dumps({"action": "approve", "comment": "smoke test"}).encode(), headers={"Content-Type": "application/json"})
            check(ok[0] == 200 and ok[2]["status"] == "approved", f"approval returned {ok[0]}")
            again = c.json("POST", f"{API}/draft-reports/{state['draft']}/review", token=state["tok"],
                           data=json.dumps({"action": "approve"}).encode(), headers={"Content-Type": "application/json"})
            check(again[0] == 409, f"a second decision was not refused (got {again[0]})")
        step("clinician hard gate: one decision only", hard_gate)

        def dashboard():
            s, _, m = c.json("GET", f"{API}/dashboard/metrics", token=state["tok"])
            check(s == 200 and m["confidence_distributions"] is None and m["clinical_predictions_enabled"] is False, "dashboard invents metrics")
        step("dashboard reports no invented confidence", dashboard)

        def audit():
            s, tok = c.login(*admin)
            check(s == 200 and tok, "admin login failed")
            check(c.json("GET", f"{API}/audit-log", token=state["tok"])[0] == 403, "clinician could read the audit log")
            seen = set()
            for action in ("upload.create", "pdf.processing_completed", "draft_report.generated"):
                s, _, rows = c.json("GET", f"{API}/audit-log?action={action}&limit=50", token=tok)
                check(s == 200 and isinstance(rows, list), f"audit-log returned {s}")
                if rows:
                    seen.add(action)
            check(seen == {"upload.create", "pdf.processing_completed", "draft_report.generated"}, f"missing audit events (found {sorted(seen)})")
        step("audit trail records the workflow (admin only)", audit)

        def corrupt():
            body, ctype = multipart({"hospital_reference_key": "SMOKE-BAD"}, "bad.pdf", b"%PDF-1.4\nthis is not really a pdf")
            s, _, b = c.json("POST", f"{API}/uploads", token=state["tok"], data=body, headers={"Content-Type": ctype})
            check(s == 201, f"corrupt-PDF upload returned {s}")
            deadline, st = time.time() + 120, None
            while time.time() < deadline:
                st = c.json("GET", f"{API}/uploads/{b['upload_id']}/processing-status", token=state["tok"])[2]
                if st["overall_state"] in SETTLED:
                    break
                time.sleep(2)
            check(st and st["overall_state"] == "rejected", f"corrupt PDF ended as {st and st['overall_state']}, expected rejected")
            check(st["draft_report_id"] is None, "a corrupt PDF produced a draft report")
        step("corrupt PDF is rejected without a draft", corrupt)
    except Failure:
        pass
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--clinician-user")
    ap.add_argument("--admin-user")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--write-pdf", metavar="PATH", help="write the synthetic 3-page test PDF to PATH and exit (used by the browser E2E)")
    a = ap.parse_args(argv)
    if a.write_pdf:
        with open(a.write_pdf, "wb") as fh:
            fh.write(synthetic_pdf())
        return 0
    if not a.clinician_user or not a.admin_user:
        ap.error("--clinician-user and --admin-user are required")
    cp, ap_ = os.environ.get("SMOKE_CLINICIAN_PASSWORD", ""), os.environ.get("SMOKE_ADMIN_PASSWORD", "")
    if not cp or not ap_:
        print("set SMOKE_CLINICIAN_PASSWORD and SMOKE_ADMIN_PASSWORD (never pass passwords on the command line)", file=sys.stderr)
        return 2
    results = run(a.base_url, (a.clinician_user, cp), (a.admin_user, ap_), a.timeout)
    failed = [r for r in results if r[1] != "PASS"]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed or len(results) < EXPECTED_STEPS else 0


if __name__ == "__main__":
    sys.exit(main())
