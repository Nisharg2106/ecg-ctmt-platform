"""
Unit tests for environment-specific CORS configuration (GAP-05).
"""
import pytest
from app.core.config import Settings
from fastapi.testclient import TestClient
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware


def test_cors_defaults_in_dev():
    s = Settings(_env_file=None, environment="dev")
    assert "http://localhost:5173" in s.cors_allowed_origins


def test_cors_parsing_from_comma_separated_string():
    s = Settings(
        _env_file=None,
        environment="dev",
        cors_allowed_origins="https://staging.ecg-ctmt.internal, https://app.staging.internal",
    )
    assert s.cors_allowed_origins == [
        "https://staging.ecg-ctmt.internal",
        "https://app.staging.internal",
    ]


def test_cors_parsing_from_json_string():
    s = Settings(
        _env_file=None,
        environment="dev",
        cors_allowed_origins='["https://staging.ecg-ctmt.internal"]',
    )
    assert s.cors_allowed_origins == ["https://staging.ecg-ctmt.internal"]


def test_cors_staging_custom_origins():
    # Production-like settings with valid credentials
    s = Settings(
        _env_file=None,
        environment="staging",
        jwt_secret_key="kR9vX2mQ7pL4wZ8nB3tY6uF1cH5jG0sD-aE",
        s3_access_key="AKIA-not-a-dev-default",
        s3_secret_key="prod-secret-value",
        database_url="postgresql+asyncpg://u:strongpw@db:5432/x",
        patient_token_hmac_key="P9xQ4mL7vR2wZ8nB5tY1uF6cH3jG0sD-aKp",
        cors_allowed_origins="https://staging.ecg-ctmt.internal",
    )
    assert s.cors_allowed_origins == ["https://staging.ecg-ctmt.internal"]


def test_cors_middleware_integration():
    test_app = FastAPI()
    test_origins = ["https://staging.ecg-ctmt.internal"]
    test_app.add_middleware(
        CORSMiddleware,
        allow_origins=test_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @test_app.get("/ping")
    def ping():
        return {"ping": "pong"}

    client = TestClient(test_app)
    # Origin in whitelist
    resp = client.get("/ping", headers={"Origin": "https://staging.ecg-ctmt.internal"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "https://staging.ecg-ctmt.internal"

    # Origin not in whitelist
    resp_bad = client.get("/ping", headers={"Origin": "https://evil.com"})
    assert resp_bad.status_code == 200
    assert "access-control-allow-origin" not in resp_bad.headers


# --- Phase 8: the ENVIRONMENT path (what docker-compose / ECS actually use). Phase 5 only tested constructor kwargs, so a
# plain comma-separated CORS_ALLOWED_ORIGINS crashed startup (pydantic-settings JSON-decoded it before the validator).
import pytest  # noqa: E402


@pytest.mark.parametrize("raw,expected", [
    ("https://a.example", ["https://a.example"]),
    ("https://a.example, https://b.example", ["https://a.example", "https://b.example"]),
    ('["https://a.example","https://b.example"]', ["https://a.example", "https://b.example"]),
    ("", []),
])
def test_cors_env_var_accepts_plain_csv_json_and_empty(monkeypatch, raw, expected):
    from app.core.config import Settings
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", raw)
    assert Settings(environment="dev").cors_allowed_origins == (expected or ["http://localhost:5173"])


def test_non_dev_with_no_origins_allows_no_cross_origin_access(monkeypatch):
    from app.core.config import Settings
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)
    s = Settings(environment="staging", jwt_secret_key="Zq8vLm3Rt9Xw2Yp7Kd4Hn6Bc1Fg5Js0Ua8Ve3Oi",
                 s3_access_key="AKIAREALLOOKINGKEY1", s3_secret_key="s3Cr3tValueWithEntropy9876xyz",
                 database_url="postgresql+asyncpg://u:Pw8Kq2ZmXv4Lr7@db:5432/x",
                 patient_token_hmac_key="Q7wN2mR9xL4pZ6vB1tY8uF3cH5jG0sD-bKm")
    assert s.cors_allowed_origins == []
