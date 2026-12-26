#!/usr/bin/env python
"""Seed Twiggy Commerce API database from the supplied dataset.

Usage (from project root):
    python scripts/seed_dataset.py [--data-dir data/import/twiggy_genie_v1]
Re-running is idempotent (upserts by source id; no duplicate rows).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal, init_db  # noqa: E402
from app.seed.importer import (  # noqa: E402
    DatasetValidationError,
    seed_database,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed Twiggy dataset")
    parser.add_argument(
        "--data-dir",
        default=get_settings().data_dir,
        help="Directory containing restaurants/dishes JSON+CSV and README",
    )
    args = parser.parse_args()
    init_db()
    db = SessionLocal()
    try:
        result = seed_database(db, args.data_dir)
        db.commit()
    except DatasetValidationError as exc:
        db.rollback()
        print(
            json.dumps({"ok": False, "errors": exc.errors}, indent=2),
            file=sys.stderr,
        )
        return 1
    except Exception as exc:  # pragma: no cover - operational failure path
        db.rollback()
        print(f"Seed failed: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()
    print(json.dumps({"ok": True, **result.as_dict()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
