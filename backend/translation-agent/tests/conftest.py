"""Make the source package and local engine services importable without installation."""
from __future__ import annotations

import sys
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_ROOT = PACKAGE_ROOT.parent / "scripts"
for root in (SCRIPTS_ROOT, PACKAGE_ROOT):
    value = str(root)
    if value not in sys.path:
        sys.path.insert(0, value)
