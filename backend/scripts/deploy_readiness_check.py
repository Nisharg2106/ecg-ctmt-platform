"""Static deployment-readiness checker (no Docker, no network). Requires PyYAML.

  python scripts/deploy_readiness_check.py [--root ..] [--json out.json]

Scope: it inspects FILES (Dockerfiles, compose files, the API entry point, repo hygiene). It cannot prove that an image builds, that
containers start, that the database migrates, or that a cloud deployment works; those need the CI pipeline and a real environment.
Severity: fail = must be fixed before calling the artefact deployable; warn = acceptable for development, not for production;
info = worth knowing. Dev files (Dockerfile, docker-compose.yml) downgrade some failures to warnings; *.prod* files do not.
Exit code 1 if any `fail`.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str  # fail | warn | info
    file: str
    message: str


def _is_prod(path: Path) -> bool:
    return ".prod" in path.name or "prod" in path.stem.lower().split(".")[-1:]


# ------------------------------------------------------------------------------------------------ Dockerfiles
def check_dockerfile(path: Path, root: Path) -> list[Finding]:
    prod = _is_prod(path)
    sev = "fail" if prod else "warn"
    rel = str(path.relative_to(root))
    lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    out: list[Finding] = []
    froms = [ln for ln in lines if ln.upper().startswith("FROM ")]
    # multi-stage builds: `FROM base` / `FROM --from` style references to an earlier stage alias are not registry images
    stages = {p[i + 1].lower() for p in (f.split() for f in froms) for i, w in enumerate(p[:-1]) if w.upper() == "AS"}
    for ln in froms:
        image = next((w for w in ln.split()[1:] if not w.startswith("--")), "")
        if image.lower() in stages:
            continue
        if image.lower() != "scratch" and not image.startswith("--") and (":" not in image or image.endswith(":latest")) and "@sha256:" not in image:
            out.append(Finding("DF-LATEST", "fail", rel, f"base image '{image}' is untagged or :latest"))
    if froms and not any("@sha256:" in f for f in froms):
        out.append(Finding("DF-DIGEST", "info", rel, "base images are tag-pinned but not digest-pinned (digest pinning gives reproducible, auditable builds)"))
    # final stage = instructions after the last FROM
    last_from = max((i for i, ln in enumerate(lines) if ln.upper().startswith("FROM ")), default=0)
    final = lines[last_from:]
    users = [ln.split(None, 1)[1].strip().split(":")[0] for ln in final if ln.upper().startswith("USER ")]
    if not users or users[-1] in ("root", "0"):
        out.append(Finding("DF-ROOT", sev, rel, "the final stage runs as root (add a non-root USER)"))
    if not any(ln.upper().startswith("HEALTHCHECK ") and "NONE" not in ln.upper() for ln in final):
        out.append(Finding("DF-HEALTH", sev, rel, "no HEALTHCHECK in the final stage"))
    if any(re.search(r"pip install .*(\[[^\]]*dev|\s-e\s)", ln) for ln in final):
        out.append(Finding("DF-DEVEXTRAS", sev, rel, "final stage installs dev extras or an editable package"))
    if any(re.search(r"\bnpm install\b", ln) for ln in lines):
        out.append(Finding("DF-NPMINSTALL", sev, rel, "uses 'npm install' (not reproducible); use 'npm ci' with the lockfile"))
    if any("build-essential" in ln for ln in final):
        out.append(Finding("DF-COMPILERS", sev, rel, "compilers (build-essential) are installed in the runtime stage"))
    cmd = " ".join(ln for ln in final if ln.upper().startswith(("CMD", "ENTRYPOINT")))
    cmd = " ".join(re.sub(r'[\[\]",]', " ", cmd).split())  # exec form ["npm", "run", "dev"] -> npm run dev
    if prod and ("npm run dev" in cmd or "--reload" in cmd):
        out.append(Finding("DF-DEVSERVER", "fail", rel, "production image starts a development server / auto-reload"))
    if any(re.match(r"COPY\s+(--\S+\s+)?\.\s+\S+", ln) for ln in lines):
        ctx = path.parent
        if not ((ctx / ".dockerignore").exists() or (ctx / f"{path.name}.dockerignore").exists()):
            out.append(Finding("DF-COPYALL", "fail", rel, "'COPY . .' with no .dockerignore: secrets/data in the context end up in image layers"))
    return out


# ------------------------------------------------------------------------------------------------ compose
_SECRETISH = re.compile(r"(?i)(secret|password|passwd|token|api[_-]?key|access[_-]?key)")


def check_compose(path: Path, root: Path) -> list[Finding]:
    prod = _is_prod(path)
    sev = "fail" if prod else "warn"
    rel = str(path.relative_to(root))
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    services = doc.get("services") or {}
    out: list[Finding] = []
    for name, sv in services.items():
        image = sv.get("image")
        if image and (":" not in image.split("/")[-1] or image.endswith(":latest")):
            out.append(Finding("CP-LATEST", sev, rel, f"service '{name}' uses unpinned image '{image}'"))
        for port in sv.get("ports", []) or []:
            if not str(port).startswith("127.0.0.1:"):
                out.append(Finding("CP-PORTS", sev, rel, f"service '{name}' publishes port '{port}' on all interfaces"))
        env = sv.get("environment") or {}
        env_items = env.items() if isinstance(env, dict) else [e.split("=", 1) if "=" in e else (e, None) for e in env]
        for k, v in env_items:
            if _SECRETISH.search(str(k)) and v not in (None, "") and not str(v).startswith("${"):
                out.append(Finding("CP-INLINE-CRED", sev, rel, f"service '{name}' sets {k} to a literal value (use a secret store/env var)"))
        cmd = " ".join(map(str, sv.get("command", []))) if isinstance(sv.get("command"), list) else str(sv.get("command", ""))
        if "--reload" in cmd:
            out.append(Finding("CP-RELOAD", sev, rel, f"service '{name}' runs with --reload"))
        if not sv.get("healthcheck") and (sv.get("build") or name in ("postgres", "redis", "minio")):
            out.append(Finding("CP-HEALTH", "warn", rel, f"service '{name}' has no healthcheck"))
        for ef in sv.get("env_file", []) or []:
            if not (path.parent / ef).exists():
                out.append(Finding("CP-ENVFILE", "warn", rel, f"service '{name}': env_file '{ef}' is not present (copy it from the .example template)"))
        deps = sv.get("depends_on") or {}
        for dep, cond in (deps.items() if isinstance(deps, dict) else [(d, {}) for d in deps]):
            if dep not in services:
                out.append(Finding("CP-REF", "fail", rel, f"service '{name}' depends on unknown service '{dep}'"))
            elif (cond or {}).get("condition") == "service_healthy" and not services[dep].get("healthcheck"):
                out.append(Finding("CP-REF", "fail", rel, f"service '{name}' waits for '{dep}' to be healthy but '{dep}' has no healthcheck"))
        if not (sv.get("mem_limit") or (sv.get("deploy") or {}).get("resources")):
            out.append(Finding("CP-LIMITS", "info", rel, f"service '{name}' has no resource limits (sizes must be measured, not guessed)"))
    if "version" in doc:
        out.append(Finding("CP-VERSION", "info", rel, "the 'version' key is obsolete in Compose v2"))
    return out


# ------------------------------------------------------------------------------------------------ app + repo
def check_app(root: Path) -> list[Finding]:
    main = root / "backend" / "app" / "main.py"
    if not main.exists():
        return [Finding("APP-MAIN", "fail", "backend/app/main.py", "API entry point not found")]
    src, rel, out = main.read_text(encoding="utf-8"), "backend/app/main.py", []
    if '"/readyz"' not in src:
        out.append(Finding("APP-READYZ", "fail", rel, "no /readyz readiness endpoint (only liveness): a load balancer cannot tell a broken API from a healthy one"))
    if re.search(r'docs_url\s*=\s*"/docs"\s*,', src) or "docs_enabled" not in src:
        out.append(Finding("APP-DOCS", "fail", rel, "interactive API docs are not gated by environment"))
    if re.search(r'allow_(methods|headers|origins)\s*=\s*\[\s*"\*"\s*\]', src):
        out.append(Finding("APP-CORS", "fail", rel, "CORS uses a wildcard"))
    if "SecurityHeadersMiddleware" not in src:
        out.append(Finding("APP-HEADERS", "fail", rel, "security-headers middleware is not installed"))
    cfg = root / "backend" / "app" / "core" / "config.py"
    if not cfg.exists() or "secret_problems" not in cfg.read_text(encoding="utf-8"):
        out.append(Finding("APP-SECRET-GUARD", "fail", "backend/app/core/config.py", "no production guard against default/placeholder secrets"))
    out.append(Finding("APP-RATELIMIT", "warn", "backend/app/api/v1/auth.py", "no login rate limiting/lockout is implemented (needs WAF/ALB rules or a shared limiter)"))
    return out


def _gitignored(root: Path, rel: str) -> bool:
    gi = root / ".gitignore"
    if not gi.exists():
        return False
    pats = [ln.strip() for ln in gi.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    name = rel.split("/")[-1]
    ignored = False
    for p in pats:
        neg, q = p.startswith("!"), p.lstrip("!")
        if re.fullmatch(re.escape(q).replace(r"\*", "[^/]*"), name) or re.fullmatch(re.escape(q).replace(r"\*", "[^/]*"), rel):
            ignored = not neg
    return ignored


def check_repo(root: Path) -> list[Finding]:
    out: list[Finding] = []
    if not list((root / ".github" / "workflows").glob("*.y*ml")):
        out.append(Finding("REPO-CI", "fail", ".github/workflows", "no CI workflow: nothing runs the tests, builds the images or scans dependencies"))
    for env in list(root.rglob("*.env")):
        rel = str(env.relative_to(root))
        if "node_modules" in rel:
            continue
        out.append(Finding("REPO-ENVFILE", "fail" if not _gitignored(root, rel) else "warn", rel,
                           "populated env file present" + ("" if _gitignored(root, rel) else " and NOT git-ignored") + " (must never be distributed)"))
    if not (root / "frontend" / "package-lock.json").exists():
        out.append(Finding("REPO-NPMLOCK", "fail", "frontend/package-lock.json", "no npm lockfile"))
    pins = (root / "backend" / "constraints.txt")
    pinned = pins.exists() and sum(1 for ln in pins.read_text().splitlines() if "==" in ln and not ln.startswith("#")) >= 20
    if not pinned and not any((root / "backend").glob("*.lock")) and not (root / "backend" / "requirements.lock").exists():
        out.append(Finding("REPO-PYLOCK", "warn", "backend/pyproject.toml", "Python dependencies are unpinned ranges (no lockfile): builds are not reproducible"))
    return out


def run(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for p in sorted(root.rglob("Dockerfile*")):
        if "node_modules" not in str(p) and not p.name.endswith(".dockerignore"):
            findings += check_dockerfile(p, root)
    for p in sorted(list(root.rglob("docker-compose*.y*ml")) + list(root.rglob("compose*.y*ml"))):
        findings += check_compose(p, root)
    return findings + check_app(root) + check_repo(root)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    findings = run(Path(a.root).resolve())
    order = {"fail": 0, "warn": 1, "info": 2}
    for f in sorted(findings, key=lambda x: (order[x.severity], x.file, x.rule)):
        print(f"[{f.severity.upper():4s}] {f.rule:16s} {f.file}: {f.message}")
    n = {s: sum(1 for f in findings if f.severity == s) for s in order}
    print(f"\n{n['fail']} fail, {n['warn']} warn, {n['info']} info")
    if a.json:
        Path(a.json).write_text(json.dumps([asdict(f) for f in findings], indent=2))
    return 1 if n["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
