"""Dependency-free static checks for environments where the app cannot be imported
(no network / packages). NOT a substitute for running the tests. Checks:

 1. every ``from app.x import name`` / ``import app.x`` resolves to a real module / top-level name,
 2. names that are loaded but never bound anywhere in the file (typo / missing import),
 3. keyword arguments passed to ORM-model and pydantic-schema constructors exist as fields.

Usage:  python scripts/static_check.py          (run from backend/)
"""
from __future__ import annotations

import ast
import builtins
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN = ["app", "tests", "alembic", "scripts"]
BUILTINS = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}


def module_file(mod: str) -> Path | None:
    p = ROOT.joinpath(*mod.split("."))
    if p.with_suffix(".py").exists():
        return p.with_suffix(".py")
    if (p / "__init__.py").exists():
        return p / "__init__.py"
    return p if p.is_dir() else None  # namespace-style dir


def top_level_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for t in ast.walk(n):
                if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store):
                    names.add(t.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                names.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, (ast.If, ast.Try, ast.With)):
            sub_stmts: list[ast.stmt] = list(getattr(n, "body", []))
            sub_stmts.extend(getattr(n, "orelse", []))
            sub_stmts.extend(getattr(n, "finalbody", []))
            if isinstance(n, ast.Try):
                for h in n.handlers:
                    sub_stmts.extend(h.body)
            names |= top_level_names(ast.Module(body=sub_stmts, type_ignores=[]))
    return names


def bound_names(tree: ast.AST) -> set[str]:
    b: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            b.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            b.add(n.name)
            if not isinstance(n, ast.ClassDef):
                a = n.args
                for arg in a.posonlyargs + a.args + a.kwonlyargs + ([a.vararg] if a.vararg else []) + ([a.kwarg] if a.kwarg else []):
                    b.add(arg.arg)
        elif isinstance(n, ast.Lambda):
            a = n.args
            for arg in a.posonlyargs + a.args + a.kwonlyargs + ([a.vararg] if a.vararg else []) + ([a.kwarg] if a.kwarg else []):
                b.add(arg.arg)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                b.add((a.asname or a.name).split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            b.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            b.update(n.names)
    return b


def class_fields(tree: ast.Module) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for n in tree.body:
        if isinstance(n, ast.ClassDef) and not any(isinstance(b, ast.FunctionDef) and b.name == "__init__" for b in n.body):
            f = {s.target.id for s in n.body if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)}
            f |= {t.id for s in n.body if isinstance(s, ast.Assign) for t in s.targets if isinstance(t, ast.Name)}
            if f:
                out[n.name] = f
    return out


def imported_modules(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            for a in n.names:
                out[a.asname or a.name] = n.module
    return out


def main() -> int:
    files = [f for d in SCAN for f in (ROOT / d).rglob("*.py")]
    trees = {f: ast.parse(f.read_text(), filename=str(f)) for f in files}
    fields: dict[str, set[str]] = {}
    for f, t in trees.items():
        if "models" in f.parts or "schemas" in f.parts:
            fields.update(class_fields(t))
    ctmt_schema = ROOT / "ctmt_extraction" / "schema.py"
    ctmt_fields = class_fields(ast.parse(ctmt_schema.read_text(), filename=str(ctmt_schema))) if ctmt_schema.is_file() else {}
    problems: list[str] = []

    for f, tree in trees.items():
        rel = f.relative_to(ROOT)
        bound = bound_names(tree)
        local_classes = class_fields(tree)
        imp_mods = imported_modules(tree)
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[0] == "app" and n.level == 0:
                mf = module_file(n.module)
                if mf is None:
                    problems.append(f"{rel}:{n.lineno} cannot resolve module {n.module}")
                    continue
                if mf.is_file():
                    names = top_level_names(trees.get(mf) or ast.parse(mf.read_text()))
                    for a in n.names:
                        if a.name != "*" and a.name not in names and module_file(f"{n.module}.{a.name}") is None:
                            problems.append(f"{rel}:{n.lineno} '{a.name}' is not defined in {n.module}")
            elif isinstance(n, ast.Import):
                for a in n.names:
                    if a.name.split(".")[0] == "app" and module_file(a.name) is None:
                        problems.append(f"{rel}:{n.lineno} cannot resolve module {a.name}")
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                if n.id not in bound and n.id not in BUILTINS:
                    problems.append(f"{rel}:{n.lineno} name '{n.id}' is never defined or imported")
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                cls = n.func.id
                src_mod = imp_mods.get(cls, "")
                if src_mod.startswith("ctmt_extraction") and cls in ctmt_fields:
                    known = ctmt_fields[cls]
                else:
                    known = local_classes.get(cls) or fields.get(cls)
                if known and cls[0].isupper():
                    for kw in n.keywords:
                        if kw.arg and kw.arg not in known:
                            problems.append(f"{rel}:{n.lineno} {cls}(...) has no field '{kw.arg}'")
    for p in sorted(set(problems)):
        print(p)
    print(f"checked {len(files)} files: {len(set(problems))} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
