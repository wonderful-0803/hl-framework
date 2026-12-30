"""Install the standalone Codex skill in a new directory. No global settings changed."""

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def install(dest: Path):
    dest = dest.expanduser().absolute()
    if dest.exists() or dest.is_symlink():
        raise SystemExit(f"目标已存在，保留原技能。请用 --dest 指定新目录 {dest}")
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "hl"
        for name in ("SKILL.md", "agents/openai.yaml", "references/onboard.md", "references/native.md"):
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "skills" / "hl" / name, path)
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(ROOT / "tools" / "build.py"),
                str(stage / "scripts" / "hl.pyz"),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        dest.mkdir(mode=0o700)
        for path in stage.iterdir():
            path.rename(dest / path.name)
    print(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=Path.home() / ".agents/skills/hl")
    install(parser.parse_args().dest)
