"""Report the installed versions of this project's pinned dependencies.

`pip freeze` is unusable in this environment because the shared interpreter
carries editable installs pointing at paths that no longer exist, so the
dependency snapshot is read from package metadata instead.
"""

from __future__ import annotations

import platform
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

PINS = [
    "fastapi",
    "uvicorn",
    "SQLAlchemy",
    "alembic",
    "psycopg",
    "pydantic",
    "httpx",
    "pytest",
]


def main() -> int:
    print(f"python: {sys.version.split()[0]}")
    print(f"platform: {platform.platform()}")
    print("")
    print("package | pinned | installed")
    requirements = Path(__file__).resolve().parents[1] / "requirements.txt"
    pinned: dict[str, str] = {}
    for line in requirements.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, spec = line.partition("==")
        pinned[name.split("[")[0].lower()] = spec
    bad = 0
    for name in PINS:
        try:
            installed = version(name)
        except PackageNotFoundError:
            installed = "MISSING"
            bad += 1
        want = pinned.get(name.lower(), "")
        flag = "" if (not want or installed.split(".")[:2] == want.split(".")[:2]) else "  <-- mismatch"
        if flag:
            bad += 1
        print(f"{name} | {want or '-'} | {installed}{flag}")
    print("")
    print(f"RESULT: {'OK' if bad == 0 else 'MISMATCH'}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
