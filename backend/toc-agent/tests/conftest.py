from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
for path in (REPO_ROOT / "backend" / "scripts", Path(__file__).resolve().parents[1]):
    sys.path.insert(0, str(path))
