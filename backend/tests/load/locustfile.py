"""Locust load test for concurrent synthetic ECG + CTMT PDF uploads (GAP-03)."""
from __future__ import annotations

import os
import sys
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
    wait_time = between(0.2, 0.8)

    def on_start(self) -> None:
        self.client.verify = False
        username = os.environ.get("LOAD_USERNAME", "fresh_clinician")
        password = os.environ.get("LOAD_PASSWORD", "Fresh16aTestPass!123")
        r = self.client.post("/api/v1/auth/login", data={"username": username, "password": password})
        r.raise_for_status()
        self.headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @task
    def upload_synthetic_pair(self) -> None:
        ref = f"LOAD16A-{uuid.uuid4().hex[:10]}"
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

        self.client.get(
            f"/api/v1/uploads/{upload_id}/processing-status",
            headers=self.headers,
            name="GET /api/v1/uploads/{id}/processing-status",
        )
