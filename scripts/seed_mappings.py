"""Seed the invoice item mapping table (delivery requirement: mapping seed data).

Run after the migration:

    python scripts/seed_mappings.py --org <uuid> --site <uuid>

Without arguments a deterministic demo organisation is used, so the command is
safe to repeat: existing rows are left untouched.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

# Make the project importable when the script is run directly from scripts/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import get_session_factory
from app.services import seed_mappings

DEMO_ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
DEMO_SITE = uuid.UUID("22222222-2222-4222-8222-222222222222")


def main() -> int:
    parser = argparse.ArgumentParser(description="Insert default invoice item mappings")
    parser.add_argument("--org", default=str(DEMO_ORG))
    parser.add_argument("--site", default=str(DEMO_SITE))
    args = parser.parse_args()

    session = get_session_factory()()
    try:
        rows = seed_mappings(session, uuid.UUID(args.org), uuid.UUID(args.site))
        for row in rows:
            print(f"{row.category:<15} {row.item_name:<40} {row.tax_code} {row.tax_rate_bp:>5} bp invoiceable={row.invoiceable}")
        print(f"RESULT: OK mappings={len(rows)}")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
