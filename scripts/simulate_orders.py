"""Advance eligible orders using the deterministic lifecycle simulator.

Usage:
    python scripts/simulate_orders.py

Reads DATABASE_URL from the environment (or .env) and advances every
non-terminal order according to elapsed time and configured durations.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db import SessionLocal, init_db  # noqa: E402
from app.domain.lifecycle import advance_all_orders  # noqa: E402


def main() -> int:
    init_db()
    db = SessionLocal()
    try:
        changed = advance_all_orders(db)
        print(f"advanced_orders={changed}")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
