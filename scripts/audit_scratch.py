import os
import sys
import csv
import json
import hashlib
from datetime import datetime
from pathlib import Path
from collections import defaultdict

PROJECT_ROOT = Path(r"c:\Users\NISHARG\Desktop\ECG-CTMT files\ecg-ctmt-platform-phase5").resolve()
PARENT_DIR = Path(r"c:\Users\NISHARG\Desktop\ECG-CTMT files").resolve()

print(f"Auditing project at: {PROJECT_ROOT}")

# Trackers
all_files = []
all_dirs = []
dir_sizes = defaultdict(int)
dir_file_counts = defaultdict(int)
hash_to_files = defaultdict(list)
name_to_files = defaultdict(list)

# Python imports graph
module_to_path = {}
path_to_imports = defaultdict(set)
imported_modules = set()

# Scan python files outside vendor to build import graph
for dp, _, fns in os.walk(PROJECT_ROOT):
    if any(skip in dp for skip in [".venv", ".ml-test-venv", "node_modules", ".git"]):
        continue
    for f in fns:
        if f.endswith(".py"):
            fp = Path(dp) / f
            rel = fp.relative_to(PROJECT_ROOT).as_posix()
            mod_name = f[:-3]
            module_to_path[mod_name] = rel
            try:
                content = fp.read_text(encoding="utf-8", errors="ignore")
                for line in content.splitlines():
                    line = line.strip()
                    if line.startswith("import ") or line.startswith("from "):
                        parts = line.replace(",", " ").split()
                        if line.startswith("from ") and len(parts) >= 2:
                            imported_modules.add(parts[1].split(".")[0])
                        elif line.startswith("import ") and len(parts) >= 2:
                            imported_modules.add(parts[1].split(".")[0])
            except Exception:
                pass

print(f"Extracted {len(imported_modules)} distinct top-level imported module names.")

# Categories
# 1. SAFE_TO_DELETE
# 2. SAFE_TO_REGENERATE
# 3. ARCHIVE_FIRST
# 4. INVESTIGATE
# 5. MUST_KEEP

# Now walk the entire project
for dp, dn, fns in os.walk(PROJECT_ROOT):
    cur_dir = Path(dp)
    rel_dir = cur_dir.relative_to(PROJECT_ROOT).as_posix() if cur_dir != PROJECT_ROOT else "."
    
    # Check directory level
    for d in dn:
        dir_path = cur_dir / d
        rel_d = dir_path.relative_to(PROJECT_ROOT).as_posix()
        all_dirs.append(rel_d)
    
    for f in fns:
        fp = cur_dir / f
        rel_f = fp.relative_to(PROJECT_ROOT).as_posix()
        try:
            st = fp.stat()
            sz = st.st_size
            mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            sz = 0
            mtime = "unknown"
            
        ext = fp.suffix.lower()
        
        # Calculate SHA256 for non-vendor files or sample files
        h = None
        if not any(skip in rel_f for skip in [".venv", ".ml-test-venv", "node_modules"]):
            try:
                if sz < 20 * 1024 * 1024: # < 20MB
                    h = hashlib.sha256(fp.read_bytes()).hexdigest()
                    hash_to_files[h].append(rel_f)
            except Exception:
                pass
                
        name_to_files[f].append(rel_f)
        
        # Update parent dir sizes
        parts = rel_f.split("/")
        for i in range(1, len(parts)):
            pdir = "/".join(parts[:i])
            dir_sizes[pdir] += sz
            dir_file_counts[pdir] += 1
            
        all_files.append({
            "path": rel_f,
            "name": f,
            "dir": rel_dir,
            "ext": ext,
            "size": sz,
            "size_mb": sz / (1024 * 1024),
            "mtime": mtime,
            "hash": h,
        })

print(f"Scanned {len(all_files)} total files and {len(all_dirs)} directories.")

# Classify each item
candidates = []
inventory = []

for item in all_files:
    rel_f = item["path"]
    f = item["name"]
    sz = item["size"]
    sz_mb = item["size_mb"]
    ext = item["ext"]
    
    # Classification logic
    is_generated = False
    is_runtime = False
    is_dev_test = False
    is_imported = False
    is_referenced = False
    is_duplicate = len(name_to_files[f]) > 1
    category = "MUST_KEEP"
    reason = "Required application or configuration asset"
    
    # 1. Virtual environments & vendor packages
    if rel_f.startswith("backend/.ml-test-venv/"):
        is_generated = True
        is_dev_test = True
        category = "SAFE_TO_DELETE"
        reason = "Disposable local ML virtual environment (1.47 GB). Can be re-created via pip/uv from ml/requirements.txt."
    elif rel_f.startswith("backend/.venv/"):
        is_generated = True
        is_dev_test = True
        category = "SAFE_TO_DELETE"
        reason = "Disposable local backend virtual environment (494 MB). Container runtime uses Docker; local venv is re-creatable via pyproject.toml."
    elif rel_f.startswith("frontend/node_modules/"):
        is_generated = True
        is_dev_test = True
        category = "SAFE_TO_REGENERATE"
        reason = "Node.js dependencies (125.5 MB). 100% reproducible from frontend/package-lock.json using npm install."
    elif rel_f.startswith("frontend/dist/"):
        is_generated = True
        category = "SAFE_TO_REGENERATE"
        reason = "Static frontend production build output. Reproducible via npm run build."
    elif "tsconfig.tsbuildinfo" in rel_f:
        is_generated = True
        category = "SAFE_TO_DELETE"
        reason = "TypeScript incremental build cache artifact. Regenerated on build/typecheck."
    elif "__pycache__" in rel_f or ext == ".pyc":
        is_generated = True
        category = "SAFE_TO_DELETE"
        reason = "Compiled Python bytecode cache file. Automatically regenerated by Python interpreter on execution."
    elif ".pytest_cache" in rel_f:
        is_generated = True
        category = "SAFE_TO_DELETE"
        reason = "Pytest execution cache directory and state. Automatically regenerated on next test run."
    elif ".ruff_cache" in rel_f:
        is_generated = True
        category = "SAFE_TO_DELETE"
        reason = "Ruff linter cache. Automatically regenerated on ruff check."
    elif "ecg_ctmt_platform_backend.egg-info" in rel_f:
        is_generated = True
        category = "SAFE_TO_DELETE"
        reason = "Python setuptools editable installation metadata. Regenerated when running pip install -e ."
    elif rel_f.startswith("docs/STAGING_") and any(rel_f.endswith(s) for s in ["ACCEPTANCE_CHECKLIST.md", "ARCHITECTURE.md", "BACKUP_AND_RECOVERY_PLAN.md", "DEPLOYMENT_PLAN.md"]):
        category = "ARCHIVE_FIRST"
        reason = "Superseded Phase 1 staging specification draft; superseded by AWS_STAGING_* Phase 2 specs."
    elif rel_f == "ml/preprocessing/ecg_normalizer.py":
        is_duplicate = True
        category = "ARCHIVE_FIRST"
        reason = "Exact duplicate of backend/app/ml/preprocessing/ecg_normalizer.py (13,150 bytes identical hash). Consolidate import to backend."
    elif rel_f.startswith("backend/app/"):
        is_runtime = True
        is_referenced = True
        category = "MUST_KEEP"
        reason = "Active backend core application code and API router endpoints."
    elif rel_f.startswith("frontend/src/"):
        is_runtime = True
        is_referenced = True
        category = "MUST_KEEP"
        reason = "Active frontend React/TypeScript UI component and state source code."
    elif rel_f.startswith("infra/"):
        is_runtime = True
        is_referenced = True
        category = "MUST_KEEP"
        reason = "Active infrastructure definition, Docker Compose orchestration, and AWS Terraform configuration."
    elif rel_f.startswith("backend/tests/") or rel_f.startswith("ml/tests/"):
        is_dev_test = True
        category = "MUST_KEEP"
        reason = "Mandatory regression, safety-gate, and scientific validity automated test suite."
    elif rel_f.startswith("backend/alembic/"):
        is_runtime = True
        category = "MUST_KEEP"
        reason = "Active database migration scripts (0001 through 0006). Required for schema evolution."
    elif rel_f.startswith("docs/"):
        category = "MUST_KEEP"
        reason = "Active architectural, clinical safety governance, QA, or regulatory documentation."
    elif rel_f.startswith("scripts/"):
        is_dev_test = True
        category = "MUST_KEEP"
        reason = "DevOps operational scripts for RDS backup, deploy, rollback, and disaster recovery drills."
    else:
        category = "INVESTIGATE"
        reason = "Requires individual manual review to establish dependency or purpose."

    rec = {
        "relative_path": rel_f,
        "name": f,
        "type": "file",
        "size_bytes": sz,
        "size_mb": f"{sz_mb:.4f}",
        "last_modified": item["mtime"],
        "referenced_by_app": "YES" if is_referenced else "NO",
        "imported_by_module": "YES" if is_imported else "NO",
        "required_runtime": "YES" if is_runtime else "NO",
        "required_dev_test": "YES" if is_dev_test else "NO",
        "auto_generated": "YES" if is_generated else "NO",
        "appears_duplicate": "YES" if is_duplicate else "NO",
        "recommendation": category,
        "reason": reason
    }
    
    inventory.append(rec)
    if category in ["SAFE_TO_DELETE", "SAFE_TO_REGENERATE", "ARCHIVE_FIRST", "INVESTIGATE"]:
        candidates.append(rec)

print(f"Total inventory records: {len(inventory)}")
print(f"Total cleanup candidates: {len(candidates)}")

# Output summary metrics
cat_sizes = defaultdict(int)
cat_counts = defaultdict(int)
for r in inventory:
    c = r["recommendation"]
    cat_counts[c] += 1
    cat_sizes[c] += r["size_bytes"]

print("\nCategory Summary:")
for c in ["SAFE_TO_DELETE", "SAFE_TO_REGENERATE", "ARCHIVE_FIRST", "INVESTIGATE", "MUST_KEEP"]:
    cnt = cat_counts[c]
    sz_mb = cat_sizes[c] / (1024 * 1024)
    print(f"  {c:20}: {cnt:6} files, {sz_mb:8.2f} MB")
