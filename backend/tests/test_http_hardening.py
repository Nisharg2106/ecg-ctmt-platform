"""Unit tests for HTTP exposure policy, security headers and readiness verdicts (no framework, no database)."""
import asyncio
import json
import unittest
from pathlib import Path

from app.core import health
from app.core.http_policy import CORS_HEADERS, CORS_METHODS, HttpPolicyError, docs_enabled, parse_cors_origins
from app.core.security_headers import SecurityHeadersMiddleware


class CorsPolicyTests(unittest.TestCase):
    def test_dev_default_is_the_vite_origin(self):
        self.assertEqual(parse_cors_origins("", "dev"), ["http://localhost:5173"])

    def test_nothing_is_allowed_by_default_outside_dev(self):
        self.assertEqual(parse_cors_origins("", "production"), [])

    def test_explicit_https_origins_are_accepted_and_normalised(self):
        self.assertEqual(parse_cors_origins(" https://app.example.org/ , https://b.example.org:8443,https://app.example.org", "production"),
                         ["https://app.example.org", "https://b.example.org:8443"])

    def test_wildcards_are_always_rejected(self):
        for raw in ("*", "https://*.example.org", "https://a.org,*"):
            for env in ("dev", "production"):
                with self.assertRaisesRegex(HttpPolicyError, "wildcard", msg=f"{raw} {env}"):   # explicit, actionable message
                    parse_cors_origins(raw, env)

    def test_http_origins_are_rejected_outside_dev(self):
        with self.assertRaises(HttpPolicyError):
            parse_cors_origins("http://app.example.org", "staging")
        self.assertEqual(parse_cors_origins("http://localhost:3000", "dev"), ["http://localhost:3000"])

    def test_paths_queries_and_garbage_are_rejected(self):
        for raw in ("https://a.org/app", "https://a.org?x=1", "a.org", "javascript:alert(1)", "https://", "https://a.org:99999999"):
            with self.assertRaises(HttpPolicyError, msg=raw):
                parse_cors_origins(raw, "production")

    def test_methods_and_headers_are_not_wildcards(self):
        self.assertNotIn("*", CORS_METHODS + CORS_HEADERS)
        self.assertLessEqual(set(CORS_METHODS), {"GET", "POST", "OPTIONS"})

    def test_docs_only_in_dev_unless_explicit(self):
        self.assertTrue(docs_enabled("dev", False))
        self.assertFalse(docs_enabled("production", False))
        self.assertTrue(docs_enabled("production", True))

    def test_main_does_not_hardcode_docs_or_wildcard_cors(self):
        src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text()
        self.assertIn('docs_url="/docs" if _docs else None', src)
        self.assertNotIn('allow_methods=["*"]', src)
        self.assertNotIn('allow_headers=["*"]', src)


def run_asgi(mw, path="/api/v1/x", existing=None, scope_type="http"):
    sent = []

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": list(existing or [])})
        await send({"type": "http.response.body", "body": b"{}"})

    async def send(m):
        sent.append(m)

    asyncio.run(mw(app)({"type": scope_type, "path": path}, None, send))
    return sent


class SecurityHeaderTests(unittest.TestCase):
    def headers(self, **kw):
        path = kw.pop("path", "/api/v1/x")
        existing = kw.pop("existing", None)
        sent = run_asgi(lambda app: SecurityHeadersMiddleware(app, api_prefix="/api/v1", **kw), path=path, existing=existing)
        return {k.decode(): v.decode() for k, v in sent[0]["headers"]}

    def test_base_headers_on_every_response(self):
        h = self.headers(path="/healthz")
        self.assertEqual((h["x-content-type-options"], h["x-frame-options"], h["referrer-policy"]), ("nosniff", "DENY", "no-referrer"))

    def test_api_responses_are_not_cacheable_but_others_are_untouched(self):
        self.assertEqual(self.headers()["cache-control"], "no-store")
        self.assertNotIn("cache-control", self.headers(path="/healthz"))

    def test_existing_headers_are_never_overwritten(self):
        h = self.headers(existing=[(b"cache-control", b"private, no-store"), (b"x-frame-options", b"SAMEORIGIN")])
        self.assertEqual((h["cache-control"], h["x-frame-options"]), ("private, no-store", "SAMEORIGIN"))

    def test_hsts_only_when_enabled(self):
        self.assertNotIn("strict-transport-security", self.headers(hsts=False))
        self.assertIn("max-age=31536000", self.headers(hsts=True)["strict-transport-security"])

    def test_body_and_non_http_scopes_pass_through(self):
        sent = run_asgi(lambda app: SecurityHeadersMiddleware(app))
        self.assertEqual(sent[1], {"type": "http.response.body", "body": b"{}"})
        seen = []

        async def lifespan_app(scope, receive, send):
            seen.append(scope["type"])

        asyncio.run(SecurityHeadersMiddleware(lifespan_app)({"type": "lifespan"}, None, None))
        self.assertEqual(seen, ["lifespan"])


class ReadinessTests(unittest.TestCase):
    def test_all_ok_is_ready(self):
        code, body = health.verdict([health.CheckResult("database", True, True, "ok"), health.CheckResult("redis", True, False, "ok")])
        self.assertEqual((code, body["status"]), (200, "ready"))

    def test_required_failure_is_503(self):
        code, body = health.verdict([health.CheckResult("database", False, True, "unreachable"), health.CheckResult("redis", True, False, "ok")])
        self.assertEqual((code, body["status"]), (503, "unavailable"))

    def test_optional_failure_is_degraded_but_still_200(self):
        code, body = health.verdict([health.CheckResult("database", True, True, "ok"), health.CheckResult("redis", False, False, "timeout")])
        self.assertEqual((code, body["status"]), (200, "degraded"))

    def test_run_check_outcomes(self):
        async def ok():
            return None

        async def slow():
            await asyncio.sleep(1)

        async def boom():
            raise ConnectionError("postgresql://user:SECRETPASSWORD@db.internal:5432/x refused")

        r = [asyncio.run(health.run_check("a", True, ok)), asyncio.run(health.run_check("b", True, slow, timeout_s=0.05)),
             asyncio.run(health.run_check("c", True, boom))]
        self.assertEqual([(x.ok, x.code) for x in r], [(True, "ok"), (False, "timeout"), (False, "unreachable")])

    def test_failure_details_never_leak_into_the_response(self):
        async def boom():
            raise ConnectionError("postgresql://user:SECRETPASSWORD@db.internal:5432/x refused")

        res = asyncio.run(health.run_check("database", True, boom))
        _, body = health.verdict([res])
        text = json.dumps(body)
        for leaked in ("SECRETPASSWORD", "db.internal", "postgresql://", "refused"):
            self.assertNotIn(leaked, text)

    def test_empty_check_list_is_ready(self):
        self.assertEqual(health.verdict([])[0], 200)


if __name__ == "__main__":
    unittest.main()
