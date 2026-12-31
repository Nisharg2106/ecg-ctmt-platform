"""Locust load test for concurrent synthetic ECG + CTMT PDF uploads with E2E completion tracking (GAP-03)."""
from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

from locust import HttpUser, between, events, task

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "ml" / "datasets"))

import synthetic_ctmt_report as ctmt_gen
from tests.fixtures.phase11.ecg_generator import EcgRenderConfig, generate_synthetic_ecg_fixture

_ECG_PDF: bytes = b""
_CTMT_PDF: bytes = b""


@events.test_start.add_listener
def _build_fixtures(environment, **kwargs):  # noqa: ARG001
    global _ECG_PDF, _CTMT_PDF
    _ECG_PDF = generate_synthetic_ecg_fixture(EcgRenderConfig(layout="3x4_rhythm", dpi=150), seed=42).pdf_bytes
    _CTMT_PDF = ctmt_gen.make_report(style="alpha", seed=7).pdf_bytes(vector=True)


class ClinicianUploadUser(HttpUser):
    wait_time = between(0.5, 1.5)

    def on_start(self) -> None:
        self.client.verify = False
        username = os.environ.get("LOAD_USERNAME", "fresh_clinician")
        password = os.environ.get("LOAD_PASSWORD", "Fresh16aTestPass!123")
        r = self.client.post("/api/v1/auth/login", data={"username": username, "password": password})
        r.raise_for_status()
        self.headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @task
    def upload_and_wait_for_completion(self) -> None:
        ref = f"LOAD16AR-{uuid.uuid4().hex[:10]}"
        t0 = time.perf_counter()
        with self.client.post(
            "/api/v1/uploads",
            headers=self.headers,
            data={"hospital_reference_key": ref},
            files=[
                ("files", ("ecg.pdf", _ECG_PDF, "application/pdf")),
                ("files", ("ctmt.pdf", _CTMT_PDF, "application/pdf")),
            ],
            name="POST /api/v1/uploads",
            catch_response=True,
        ) as resp:
            if resp.status_code != 201:
                resp.failure(f"unexpected status {resp.status_code}: {resp.text[:200]}")
                return
            upload_id = resp.json()["upload_id"]

        if os.environ.get("LOCUST_WAIT_E2E", "1") != "1":
            self.client.get(
                f"/api/v1/uploads/{upload_id}/processing-status",
                headers=self.headers,
                name="GET /api/v1/uploads/{id}/processing-status",
            )
            return

        completed = False
        exc: Exception | None = None
        for _ in range(90):
            r_st = self.client.get(
                f"/api/v1/uploads/{upload_id}/processing-status",
                headers=self.headers,
                name="GET /api/v1/uploads/{id}/processing-status",
            )
            if r_st.status_code == 200:
                data = r_st.json()
                if data.get("draft_report_id") and data.get("overall_state") not in ("processing", "pending"):
                    completed = True
                    break
                if data.get("overall_state") in ("failed", "no_reviewable_content"):
                    exc = RuntimeError(f"upload ended in {data.get('overall_state')}")
                    break
            time.sleep(1.0)
        if not completed and exc is None:
            exc = TimeoutError(f"upload {upload_id} did not complete within 90s")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        events.request.fire(
            request_type="E2E",
            name="upload_to_draft_completed",
            response_time=elapsed_ms,
            response_length=0,
            exception=exc,
        )
