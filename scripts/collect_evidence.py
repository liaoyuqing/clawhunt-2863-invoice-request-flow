"""Run every delivery command and store the raw output under docs/checks/.

    python scripts/collect_evidence.py

The script fails (non-zero exit) if any step fails, so a green log set can only
be produced by a genuinely green run. The database URL is read from FIN_DB_URL
and never written to a log: only the database name and server version are
recorded.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "checks"
PY = sys.executable


def run(name: str, args: list[str]) -> tuple[bool, str]:
    started = datetime.now(UTC)
    proc = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=1800)
    took = (datetime.now(UTC) - started).total_seconds()
    shown = ["python" if a == PY else a for a in args]
    body = (
        f"$ {shown[0]} " + " ".join(shown[1:]) + "\n"
        f"# started={started.isoformat(timespec='seconds')} duration_s={took:.2f}\n"
        f"# exit_code={proc.returncode}\n"
        "--- stdout ---\n"
        f"{proc.stdout}\n"
        "--- stderr ---\n"
        f"{proc.stderr}\n"
    )
    body = body.replace(PY, "python").replace(str(ROOT), "<repo>").replace(str(ROOT).replace(chr(92), "/"), "<repo>")
    body = re.sub(r"[A-Za-z]:\\[^\s'\",;)]+", "<path>", body)
    (OUT / f"{name}.log").write_text(body, encoding="utf-8")
    print(f"{name:<28} exit={proc.returncode} {took:6.2f}s")
    return proc.returncode == 0, body


def shape_report() -> str:
    """Read-only dump of the schema this delivery owns."""

    from sqlalchemy import text

    sys.path.insert(0, str(ROOT))
    from app.db import get_engine

    lines: list[str] = []
    with get_engine().connect() as conn:
        version = conn.execute(text("select version()" )).scalar_one()
        dbname = conn.execute(text("select current_database()")).scalar_one()
        lines.append(f"database: {dbname}")
        lines.append(f"server: {version}")
        lines.append("")
        lines.append("table | column | type | nullable | default")
        rows = conn.execute(
            text(
                "select table_name, column_name, data_type, is_nullable, column_default "
                "from information_schema.columns where table_schema = 'fin2863' "
                "order by table_name, ordinal_position"
            )
        ).all()
        for table, column, dtype, nullable, default in rows:
            lines.append(f"{table} | {column} | {dtype} | {nullable} | {default or ''}")
        lines.append("")
        lines.append("index | table | definition")
        idx = conn.execute(
            text(
                "select indexname, tablename, indexdef from pg_indexes "
                "where schemaname = 'fin2863' order by tablename, indexname"
            )
        ).all()
        for name, table, definition in idx:
            lines.append(f"{name} | {table} | {definition}")
        lines.append("")
        lines.append("constraint | table | definition")
        cons = conn.execute(
            text(
                "select conname, conrelid::regclass as tbl, pg_get_constraintdef(oid) as def "
                "from pg_constraint where connamespace = 'fin2863'::regnamespace "
                "order by conrelid::regclass::text, conname"
            )
        ).all()
        for name, table, definition in cons:
            lines.append(f"{name} | {table} | {definition}")
        lines.append("")
        lines.append("trigger | table | timing | event")
        trg = conn.execute(
            text(
                "select trigger_name, event_object_table, action_timing, event_manipulation "
                "from information_schema.triggers where trigger_schema = 'fin2863' "
                "order by event_object_table, trigger_name"
            )
        ).all()
        for name, table, timing, event in trg:
            lines.append(f"{name} | {table} | {timing} | {event}")
        lines.append("")
        lines.append(f"table_count: {len({r[0] for r in rows})}")
    return "\n".join(lines) + "\n"


def main() -> int:
    if not os.environ.get("FIN_DB_URL"):
        print("FIN_DB_URL is not set", file=sys.stderr)
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    env_url = os.environ["FIN_DB_URL"]

    steps = [
        ("python-version", [PY, "-c", "import sys,platform;print(sys.version);print(platform.platform())"]),
        ("dependency-report", [PY, "scripts/dependency_report.py"]),
        ("alembic-upgrade", [PY, "-m", "alembic", "upgrade", "head"]),
        ("alembic-current", [PY, "-m", "alembic", "current"]),
        ("alembic-check", [PY, "-m", "alembic", "check"]),
        ("seed-mappings", [PY, "scripts/seed_mappings.py"]),
        ("pytest-full", [PY, "-m", "pytest", "-v"]),
        ("ac-probe", [PY, "scripts/ac_probe.py"]),
        ("negative-control", [PY, "scripts/negative_control.py"]),
    ]

    failures: list[str] = []
    for name, args in steps:
        ok, _ = run(name, args)
        if not ok:
            failures.append(name)

    report = shape_report()
    (OUT / "schema-report.log").write_text(report, encoding="utf-8")
    print("schema-report                exit=0")

    # The migration is reversible; prove it and put the schema back.
    ok_down, _ = run("alembic-downgrade", [PY, "-m", "alembic", "downgrade", "base"])
    if not ok_down:
        failures.append("alembic-downgrade")
    ok_up, _ = run("alembic-upgrade-again", [PY, "-m", "alembic", "upgrade", "head"])
    if not ok_up:
        failures.append("alembic-upgrade-again")

    summary = (
        "# evidence run\n"
        f"generated_at={datetime.now(UTC).isoformat(timespec='seconds')}\n"
        f"database_name={env_url.rsplit('/', 1)[-1]}\n"
        f"steps={len(steps) + 3}\n"
        f"failed={failures}\n"
        f"RESULT: {'PASS' if not failures else 'FAIL'}\n"
    )
    (OUT / "summary.log").write_text(summary, encoding="utf-8")
    print(summary)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
