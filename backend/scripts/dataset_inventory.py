"""Read-only CLI for Phase 11 Stage G aggregate dataset inventory."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.models.base import AsyncSessionLocal
from app.services.dataset_inventory import build_dataset_inventory, format_inventory_text


async def _run() -> dict:
    async with AsyncSessionLocal() as session:
        return await build_dataset_inventory(session)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only aggregate dataset inventory")
    parser.add_argument("--json", action="store_true", help="Print aggregate inventory as JSON")
    parser.add_argument("--out", type=Path, default=None, help="Optional file path to write output")
    args = parser.parse_args(argv)

    report = asyncio.run(_run())
    output = json.dumps(report, indent=2) if args.json else format_inventory_text(report)

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
