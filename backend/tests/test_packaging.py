"""The wheel must contain the WHOLE application. Dockerfile.prod installs only the wheel (it does not copy app/), so a wheel that
omits sub-packages produces an image whose API cannot import. A wheel that merely *builds* proves nothing: inspect its contents."""
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

# Leaf modules with no third-party imports: importable from the wheel alone, even where fastapi/sqlalchemy are not installed.
PURE_MODULES = ["app.orchestration.state", "app.core.http_policy", "app.core.secret_policy", "app.core.security_headers",
                "app.core.health", "app.ml_contracts.common", "ctmt_extraction.schema"]


def build_wheel(dest: str) -> str:
    r = subprocess.run([sys.executable, "-m", "pip", "wheel", ".", "--no-deps", "--no-build-isolation", "-q", "-w", dest],
                       cwd=BACKEND, capture_output=True, text=True)
    if r.returncode != 0:
        raise unittest.SkipTest(f"cannot build a wheel here (setuptools missing?): {r.stderr[-200:]}")
    shutil.rmtree(BACKEND / "build", ignore_errors=True)
    for egg in BACKEND.glob("*.egg-info"):
        shutil.rmtree(egg, ignore_errors=True)
    return glob.glob(os.path.join(dest, "*.whl"))[0]


class WheelContentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.wheel = build_wheel(cls.tmp)
        cls.names = set(zipfile.ZipFile(cls.wheel).namelist())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_every_application_module_is_in_the_wheel(self):
        on_disk = {str(p.relative_to(BACKEND)).replace("\\", "/") for p in (BACKEND / "app").rglob("*.py")}
        on_disk |= {str(p.relative_to(BACKEND)).replace("\\", "/") for p in (BACKEND / "digitization").rglob("*.py")}
        on_disk |= {str(p.relative_to(BACKEND)).replace("\\", "/") for p in (BACKEND / "ctmt_extraction").rglob("*.py")}
        self.assertGreater(len(on_disk), 50)
        self.assertEqual(sorted(on_disk - self.names), [], "modules missing from the wheel")

    def test_nested_packages_the_api_needs_are_present(self):
        for n in ("app/main.py", "app/api/v1/router.py", "app/core/config.py", "app/models/__init__.py", "app/services/ingestion_service.py",
                  "app/workers/pdf_pipeline_worker.py", "app/pdfpipeline/pipeline.py", "digitization/pipeline.py", "digitization/schema.py",
                  "ctmt_extraction/registry.py", "ctmt_extraction/schema.py"):
            self.assertIn(n, self.names)

    def test_nothing_that_must_not_ship_is_in_the_wheel(self):
        leaked = [n for n in self.names if n.startswith(("tests/", "scripts/", "alembic/")) or n.endswith((".env", ".pdf", ".pyc"))]
        self.assertEqual(leaked, [])

    def test_every_package_directory_has_an_init(self):
        for d in {p.parent for p in (BACKEND / "app").rglob("*.py")}:
            self.assertTrue((d / "__init__.py").exists(), f"{d.relative_to(BACKEND)} would be an implicit namespace package")

    def test_modules_import_from_the_wheel_alone(self):
        """Unpack the wheel, run Python OUTSIDE the repo with only that directory on the path, and import pure modules."""
        target = Path(self.tmp) / "site"
        zipfile.ZipFile(self.wheel).extractall(target)
        code = ("import importlib, sys\n"
                f"mods = {PURE_MODULES!r}\n"
                "for m in mods:\n"
                "    mod = importlib.import_module(m)\n"
                "    assert str(mod.__file__).startswith(sys.argv[1]), (m, mod.__file__)\n"
                "print('ok', len(mods))\n")
        env = {"PYTHONPATH": str(target), "PATH": os.environ.get("PATH", "")}
        if "SYSTEMROOT" in os.environ:
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        r = subprocess.run([sys.executable, "-c", code, str(target)], cwd=self.tmp, env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ok 7", r.stdout)


class ProductionImageAssumptionTests(unittest.TestCase):
    def test_prod_dockerfile_relies_on_the_wheel_not_on_copied_sources(self):
        """If this ever changes (e.g. `COPY app ./app` into the runtime), the wheel-completeness test above is no longer the only guard."""
        runtime = (BACKEND / "Dockerfile.prod").read_text().split("AS runtime")[1]
        self.assertNotIn("COPY --chown=app:app app ", runtime)
        self.assertIn("COPY --from=build /install /usr/local", runtime)

    def test_pyproject_uses_package_discovery(self):
        cfg = tomllib.loads((BACKEND / "pyproject.toml").read_text())["tool"]["setuptools"]
        self.assertNotIsInstance(cfg.get("packages"), list, "an explicit package list will miss nested packages")
        self.assertEqual(cfg["packages"]["find"]["include"], ["app*", "digitization*", "ctmt_extraction*"])


if __name__ == "__main__":
    unittest.main()
