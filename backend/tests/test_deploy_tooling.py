"""Tests for the deployment tooling: the readiness checker and the smoke test (verified against a stub API)."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "scripts"))
import deploy_readiness_check as drc  # noqa: E402
import smoke_test as smoke  # noqa: E402


# ============================================================================================ readiness checker
def write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


GOOD_PROD = """FROM python:3.11-slim AS build
RUN apt-get update && apt-get install -y build-essential
COPY app ./app
RUN pip install --prefix=/install .
FROM python:3.11-slim
COPY --from=build /install /usr/local
USER 10001
HEALTHCHECK CMD curl -f http://localhost/healthz
CMD ["uvicorn", "app.main:app"]
"""
BAD_PROD = """FROM python:latest
RUN apt-get install -y build-essential
COPY . .
RUN pip install -e ".[dev]"
RUN npm install
CMD ["npm", "run", "dev"]
"""


def rules(findings, severity=None):
    return {f.rule for f in findings if severity is None or f.severity == severity}


class DockerfileRuleTests(unittest.TestCase):
    def check(self, name, text, ignore=False):
        root = Path(tempfile.mkdtemp())
        p = write(root, name, text)
        if ignore:
            write(root, ".dockerignore", ".env\n")
        return drc.check_dockerfile(p, root)

    def test_good_production_dockerfile_has_no_failures(self):
        self.assertEqual(rules(self.check("Dockerfile.prod", GOOD_PROD), "fail"), set())

    def test_bad_production_dockerfile_fails_each_rule(self):
        f = self.check("Dockerfile.prod", BAD_PROD)
        self.assertEqual(rules(f, "fail"), {"DF-LATEST", "DF-ROOT", "DF-HEALTH", "DF-DEVEXTRAS", "DF-NPMINSTALL", "DF-COMPILERS",
                                            "DF-DEVSERVER", "DF-COPYALL"})

    def test_same_problems_are_warnings_in_a_dev_dockerfile(self):
        f = self.check("Dockerfile", BAD_PROD.replace("python:latest", "python:3.11-slim"))
        self.assertEqual(rules(f, "fail"), {"DF-COPYALL"})                      # leaking secrets into layers is never just a warning
        self.assertTrue({"DF-ROOT", "DF-HEALTH", "DF-DEVEXTRAS", "DF-NPMINSTALL"} <= rules(f, "warn"))

    def test_dockerignore_satisfies_copy_all(self):
        self.assertNotIn("DF-COPYALL", rules(self.check("Dockerfile.prod", "FROM a:1\nCOPY . .\nUSER 1\nHEALTHCHECK CMD true\n", ignore=True)))

    def test_per_dockerfile_dockerignore_is_recognised(self):
        root = Path(tempfile.mkdtemp())
        p = write(root, "Dockerfile.prod", "FROM a:1\nCOPY . .\nUSER 1\nHEALTHCHECK CMD true\n")
        write(root, "Dockerfile.prod.dockerignore", ".env\n")
        self.assertNotIn("DF-COPYALL", rules(drc.check_dockerfile(p, root)))

    def test_explicit_root_user_is_root(self):
        f = self.check("Dockerfile.prod", "FROM a:1\nUSER root\nHEALTHCHECK CMD true\n")
        self.assertIn("DF-ROOT", rules(f, "fail"))

    def test_user_in_an_earlier_stage_does_not_count(self):
        f = self.check("Dockerfile.prod", "FROM a:1 AS build\nUSER 1000\nFROM b:1\nHEALTHCHECK CMD true\n")
        self.assertIn("DF-ROOT", rules(f, "fail"))


GOOD_COMPOSE = """services:
  db:
    image: postgres:16
    ports: ["127.0.0.1:5432:5432"]
    healthcheck: {test: ["CMD", "true"]}
  api:
    build: .
    healthcheck: {test: ["CMD", "true"]}
    depends_on:
      db: {condition: service_healthy}
    environment:
      JWT_SECRET_KEY: ${JWT_SECRET_KEY}
"""
BAD_COMPOSE = """services:
  db:
    image: postgres:latest
    ports: ["5432:5432"]
  api:
    build: .
    command: uvicorn app.main:app --reload
    depends_on:
      db: {condition: service_healthy}
      ghost: {condition: service_started}
    environment:
      DB_PASSWORD: hunter2
"""


class ComposeRuleTests(unittest.TestCase):
    def check(self, name, text):
        root = Path(tempfile.mkdtemp())
        return drc.check_compose(write(root, name, text), root)

    def test_good_compose_has_no_failures(self):
        self.assertEqual(rules(self.check("docker-compose.prod.yml", GOOD_COMPOSE), "fail"), set())

    def test_bad_production_compose_fails_each_rule(self):
        f = self.check("docker-compose.prod.yml", BAD_COMPOSE)
        self.assertEqual(rules(f, "fail"), {"CP-LATEST", "CP-PORTS", "CP-INLINE-CRED", "CP-RELOAD", "CP-REF"})

    def test_dev_compose_downgrades_but_reference_errors_stay_fatal(self):
        f = self.check("docker-compose.yml", BAD_COMPOSE)
        self.assertEqual(rules(f, "fail"), {"CP-REF"})
        self.assertTrue({"CP-LATEST", "CP-PORTS", "CP-INLINE-CRED", "CP-RELOAD"} <= rules(f, "warn"))

    def test_missing_env_file_is_reported(self):
        f = self.check("docker-compose.yml", "services:\n  a:\n    image: x:1\n    env_file: [missing.env]\n")
        self.assertIn("CP-ENVFILE", rules(f, "warn"))


class RepoAndAppRuleTests(unittest.TestCase):
    def test_missing_ci_and_lockfile_fail(self):
        root = Path(tempfile.mkdtemp())
        self.assertTrue({"REPO-CI", "REPO-NPMLOCK"} <= rules(drc.check_repo(root), "fail"))
        write(root, ".github/workflows/ci.yml", "name: x\n")
        write(root, "frontend/package-lock.json", "{}")
        self.assertEqual(rules(drc.check_repo(root), "fail"), set())

    def test_populated_env_file_must_be_ignored(self):
        root = Path(tempfile.mkdtemp())
        write(root, ".github/workflows/ci.yml", "x: 1\n")
        write(root, "frontend/package-lock.json", "{}")
        write(root, "infra/backend.env", "A=1\n")
        self.assertIn("REPO-ENVFILE", rules(drc.check_repo(root), "fail"))
        write(root, ".gitignore", "*.env\n!*.env.example\n")
        self.assertNotIn("REPO-ENVFILE", rules(drc.check_repo(root), "fail"))
        self.assertIn("REPO-ENVFILE", rules(drc.check_repo(root), "warn"))      # still reported: it must not be distributed

    def test_app_rules_detect_missing_hardening(self):
        root = Path(tempfile.mkdtemp())
        write(root, "backend/app/main.py", 'app = FastAPI(docs_url="/docs",)\nallow_methods=["*"]\n')
        write(root, "backend/app/core/config.py", "class Settings: pass\n")
        self.assertEqual(rules(drc.check_app(root), "fail"), {"APP-READYZ", "APP-DOCS", "APP-CORS", "APP-HEADERS", "APP-SECRET-GUARD"})

    def test_real_repository_has_no_readiness_failures(self):
        """Regression gate: production artefacts, app hardening and repo hygiene must stay at zero failures."""
        fails = [f for f in drc.run(ROOT) if f.severity == "fail"]
        self.assertEqual(fails, [], "\n".join(f"{f.rule} {f.file}: {f.message}" for f in fails))

    def test_real_repository_reports_known_open_items_honestly(self):
        found = rules(drc.run(ROOT))
        self.assertIn("APP-RATELIMIT", found)        # login rate limiting is NOT implemented: the checker must keep saying so
        self.assertNotIn("REPO-PYLOCK", found)       # Phase 8: resolved by backend/constraints.txt (exact, audited versions)

    def test_cli_exit_code(self):
        root = Path(tempfile.mkdtemp())
        self.assertEqual(drc.main(["--root", str(root)]), 1)


# ============================================================================================ smoke test vs stub
class Stub(BaseHTTPRequestHandler):
    faults: set = set()
    polls: dict = {}
    approved: set = set()

    def log_message(self, *a):
        pass

    def send(self, code, obj=None, raw=None, headers=None):
        body = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def who(self):
        return {"Bearer tok-clin": "clin", "Bearer tok-admin": "admin"}.get(self.headers.get("Authorization", ""))

    def do_GET(self):
        p, f, w = self.path.split("?")[0], Stub.faults, self.who()
        h = {} if "no_headers" in f else {"X-Content-Type-Options": "nosniff"}
        if p == "/healthz":
            return self.send(200, {"status": "ok"}, headers=h)
        if p == "/readyz":
            return self.send(200, {"status": "ready", "checks": [{"name": "database", "ok": "db_down" not in f, "required": True, "code": "ok"}]})
        if w is None:
            return self.send(401, {"detail": "no"})
        if p.endswith("/processing-status"):
            uid = p.split("/")[-2]
            if uid.startswith("bad"):
                return self.send(200, {"overall_state": "rejected", "draft_report_id": None, "pdf_jobs": [], "clinical_predictions_enabled": False})
            n = Stub.polls[uid] = Stub.polls.get(uid, 0) + 1
            state = "approved" if uid in Stub.approved else "processing" if n < 2 else "awaiting_clinician_review"
            return self.send(200, {"overall_state": state, "draft_report_id": "d1", "pdf_jobs": [], "clinical_predictions_enabled": "preds_on" in f})
        if p.endswith("/pdf-manifests"):
            pages = [{"page_number": n, "page_type": "ecg", "confidence_calibrated": "calibrated" in f} for n in (1, 2, 3)]
            return self.send(200, [{"job_id": "j1", "status": "completed", "pages": pages}])
        if p.endswith("/review-queue/items"):
            item = {"draft_report_id": "d1", "upload_id": "u1"}
            return self.send(200, {"items": [item, item] if "two_drafts" in f else [item], "total": 1})
        if p.startswith("/api/v1/draft-reports/"):
            return self.send(200, {"status": "pending_review", "narrative_text": "[Templated draft - x", "clinical_predictions_enabled": False})
        if p.endswith("/preview"):
            cc = {} if "cacheable" in f else {"Cache-Control": "no-store"}
            return self.send(200, raw=b"\xff\xd8\xff", headers=cc)
        if p.endswith("/dashboard/metrics"):
            return self.send(200, {"confidence_distributions": {"x": 1} if "invented" in f else None, "clinical_predictions_enabled": False})
        if p.endswith("/audit-log") or "/audit-log?" in self.path:
            if w != "admin":
                return self.send(403, {"detail": "no"})
            action = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("action", [""])[0]
            return self.send(200, [] if action == "draft_report.generated" and "no_audit" in f else [{"action": action}])
        self.send(404, {"detail": "nf"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n)
        p, f = self.path, Stub.faults
        if p.endswith("/auth/login"):
            q = urllib.parse.parse_qs(body.decode())
            tok = {("clin", "pw1"): "tok-clin", ("admin", "pw2"): "tok-admin"}.get((q["username"][0], q["password"][0]))
            return self.send(200, {"access_token": tok}) if tok else self.send(401, {"detail": "bad"})
        if self.who() is None:
            return self.send(401, {"detail": "no"})
        if p.endswith("/uploads"):
            return self.send(201, {"upload_id": "bad1" if b"not really a pdf" in body else "u1", "pdf_jobs_enqueued": 1})
        if p.endswith("/review"):
            if "d1" in Stub.approved and "no_gate" not in f:
                return self.send(409, {"detail": "already decided"})
            Stub.approved.update({"d1", "u1"})
            return self.send(200, {"status": "approved"})
        self.send(404, {"detail": "nf"})


class SmokeAgainstStubTests(unittest.TestCase):
    def setUp(self):
        Stub.faults, Stub.polls, Stub.approved = set(), {}, set()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

        def _stop_server():
            self.server.shutdown()
            self._thread.join(timeout=2.0)
            self.server.server_close()

        self.addCleanup(_stop_server)
        self._sleep = smoke.time.sleep
        smoke.time.sleep = lambda s: None
        self.addCleanup(lambda: setattr(smoke.time, "sleep", self._sleep))

    def run_smoke(self, *faults, timeout=5):
        Stub.faults, Stub.polls, Stub.approved = set(faults), {}, set()
        return smoke.run(f"http://127.0.0.1:{self.server.server_address[1]}", ("clin", "pw1"), ("admin", "pw2"), timeout, log=lambda *_: None)

    def test_a_correct_system_passes_every_step(self):
        res = self.run_smoke()
        self.assertEqual(len(res), smoke.EXPECTED_STEPS)
        self.assertTrue(all(s == "PASS" for _, s in res), res)

    def expect_failure(self, fault, step_fragment):
        res = self.run_smoke(fault)
        failed = [n for n, s in res if s != "PASS"]
        self.assertEqual(len(failed), 1, (fault, res))
        self.assertIn(step_fragment, failed[0], (fault, failed))
        self.assertEqual(res[-1][1][:4], "FAIL")                      # the scenario stops at the first failure

    def test_each_broken_promise_is_detected(self):
        for fault, step in [("no_headers", "liveness"), ("db_down", "readiness"), ("preds_on", "pipeline settles"),
                            ("calibrated", "manifest"), ("two_drafts", "exactly one"), ("cacheable", "preview"),
                            ("no_gate", "hard gate"), ("invented", "dashboard"), ("no_audit", "audit")]:
            with self.subTest(fault=fault):
                self.expect_failure(fault, step)

    def test_wrong_credentials_fail_cleanly(self):
        Stub.faults, Stub.polls, Stub.approved = set(), {}, set()
        res = smoke.run(f"http://127.0.0.1:{self.server.server_address[1]}", ("clin", "WRONG"), ("admin", "pw2"), 5, log=lambda *_: None)
        self.assertEqual(res[-1][0], "authentication")
        self.assertTrue(res[-1][1].startswith("FAIL"))

    def test_pipeline_timeout_is_reported_not_hung(self):
        Stub.faults = set()
        orig = Stub.do_GET

        def stuck(self):
            if self.path.endswith("/processing-status"):
                return self.send(200, {"overall_state": "processing", "draft_report_id": None, "pdf_jobs": [], "clinical_predictions_enabled": False})
            return orig(self)

        Stub.do_GET = stuck
        self.addCleanup(lambda: setattr(Stub, "do_GET", orig))
        res = self.run_smoke(timeout=0)
        self.assertIn("did not reach awaiting_clinician_review", res[-1][1])

    def test_passwords_are_not_accepted_on_the_command_line(self):
        self.assertEqual(smoke.main(["--clinician-user", "a", "--admin-user", "b"]), 2)            # env vars absent -> usage error

    def test_a_run_with_missing_steps_is_never_a_pass(self):
        import os
        from unittest import mock

        env = {"SMOKE_CLINICIAN_PASSWORD": "x", "SMOKE_ADMIN_PASSWORD": "y"}
        args = ["--clinician-user", "a", "--admin-user", "b"]
        with mock.patch.dict(os.environ, env), mock.patch.object(smoke, "run", return_value=[("s", "PASS")] * (smoke.EXPECTED_STEPS - 1)):
            self.assertEqual(smoke.main(args), 1)                     # all-pass but incomplete (a step was dropped)
        with mock.patch.dict(os.environ, env), mock.patch.object(smoke, "run", return_value=[("s", "PASS")] * smoke.EXPECTED_STEPS):
            self.assertEqual(smoke.main(args), 0)
        with mock.patch.dict(os.environ, env), mock.patch.object(smoke, "run", return_value=[("s", "PASS")] * 11 + [("t", "FAIL: x")]):
            self.assertEqual(smoke.main(args), 1)

    def test_helpers(self):
        body, ctype = smoke.multipart({"k": "v"}, "f.pdf", b"DATA")
        boundary = ctype.split("boundary=")[1]
        self.assertIn(f"--{boundary}--".encode(), body)
        self.assertIn(b'name="files"; filename="f.pdf"', body)
        self.assertTrue(smoke.synthetic_pdf().startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()


class MultiStageAliasTests(unittest.TestCase):
    """Phase 8: `FROM base` (an earlier stage alias) must not be reported as an untagged registry image."""

    def test_stage_alias_is_not_flagged_but_real_untagged_images_are(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            f = root / "Dockerfile"
            f.write_text("FROM python:3.11-slim AS base\nFROM base AS builder\nFROM ubuntu\n")
            found = [x.message for x in drc.check_dockerfile(f, root) if x.rule == "DF-LATEST"]
            self.assertEqual(found, ["base image 'ubuntu' is untagged or :latest"])


class PinFileRuleTests(unittest.TestCase):
    def test_unpinned_backend_is_still_reported(self):
        import shutil
        import tempfile
        from pathlib import Path

        repo = Path(drc.__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "backend").mkdir()
            (root / "frontend").mkdir()
            (root / "frontend" / "package-lock.json").write_text("{}")
            rules = [f.rule for f in drc.check_repo(root)] if hasattr(drc, "check_repo") else None
            if rules is None:
                self.skipTest("check_repo entry point not available")
            self.assertIn("REPO-PYLOCK", rules)
            shutil.copy(repo / "backend" / "constraints.txt", root / "backend" / "constraints.txt")
            self.assertNotIn("REPO-PYLOCK", [f.rule for f in drc.check_repo(root)])
