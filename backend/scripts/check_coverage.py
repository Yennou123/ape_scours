"""Enforce the 85% coverage floor on each sensitive module.

The test suite writes ``.coverage`` through pytest-cov; this script checks
accounts, access, audit and encryption separately so a well-covered module
cannot hide a gap in another one. Run from ``backend/`` after ``pytest --cov``.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

from coverage import Coverage

ROOT = Path(__file__).resolve().parents[1]
MINIMUM = 85
SCOPES: dict[str, tuple[str, ...]] = {
    "accounts": ("apps/accounts/*.py",),
    "access": ("apps/access/*.py",),
    "audit": ("apps/audit/*.py",),
    "encryption": (
        "apps/patients/crypto.py",
        "apps/documents/services.py",
    ),
}


def main() -> int:
    """Print each scope percentage and return 1 when one is below 85%."""
    os.chdir(ROOT)
    if not (ROOT / ".coverage").exists():
        print("No .coverage data; run pytest --cov first.")
        return 1

    coverage = Coverage()
    coverage.load()
    failed = False
    for name, patterns in SCOPES.items():
        output = io.StringIO()
        percent = coverage.report(file=output, include=list(patterns))
        status = "OK" if percent >= MINIMUM else "FAIL"
        print(f"{name}: {percent:.2f}% ({status}, minimum {MINIMUM}%)")
        if percent < MINIMUM:
            failed = True
            print(output.getvalue())

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
