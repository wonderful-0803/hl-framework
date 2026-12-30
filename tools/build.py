"""Build a portable stdlib zip application. Only package code and templates."""

import shutil
import sys
import tempfile
import zipapp
from pathlib import Path

root = Path(__file__).resolve().parent.parent
target = Path(sys.argv[1] if len(sys.argv) > 1 else root / "dist" / "hl.pyz").resolve()
target.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as d:
    src = Path(d)
    shutil.copytree(
        root / "hl", src / "hl", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".hl", ".git")
    )
    (src / "__main__.py").write_text("from hl.__main__ import main\nraise SystemExit(main())\n")
    zipapp.create_archive(src, target, interpreter="/usr/bin/env python3", compressed=True)
    target.chmod(0o755)
print(target)
