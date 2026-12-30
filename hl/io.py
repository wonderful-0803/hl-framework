"""Only explicit policy trees enter the snapshot store. Never overwrite a checkout."""

from __future__ import annotations

import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path


class Invalid(ValueError):
    """An invalid experiment, not a low-scoring candidate."""


def require(ok, message):
    if not ok:
        raise Invalid(message)


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def label(value):
    require(
        isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value),
        f"非法标识 {value!r}",
    )
    return value


def pairs(entries):
    result = {}
    for key, value in entries:
        require(key not in result, f"重复的 JSON 字段 {key}")
        result[key] = value
    return result


def parse(data):
    def reject(v):
        raise Invalid(f"非法数值 {v}")

    return json.loads(data, object_pairs_hook=pairs, parse_constant=reject)


def read(path):
    return parse(Path(path).read_text(encoding="utf-8"))


def encode(obj, *, pretty=False):
    return json.dumps(
        obj,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
        indent=2 if pretty else None,
        separators=None if pretty else (",", ":"),
    )


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checksum(obj):
    return sha(encode(obj).encode())


def atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as tmp:
        tmp.write(text)
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def write(path, obj):
    atomic(path, encode(obj, pretty=True) + "\n")


def inside(root, name):
    require(isinstance(name, str) and name and not Path(name).is_absolute(), "需要项目相对路径")
    path = root / name
    require(
        ".." not in Path(name).parts
        and ".hl" not in Path(name).parts
        and path.resolve() == path
        and path != root,
        f"路径超界或指向链接 {name}",
    )
    return path


def digest_tree(folder, manifest_without_id=False):
    folder = Path(folder)
    require(folder.is_dir() and not folder.is_symlink(), f"需要真实目录 {folder}")
    items = []

    def fail(err):
        raise err

    for base, dirs, files in os.walk(folder, onerror=fail):
        for name in sorted(dirs + files):
            p = Path(base) / name
            key = p.relative_to(folder).as_posix()
            mode = p.lstat().st_mode
            require(
                name not in {".hl", ".git", ".env", "__pycache__"} and not name.startswith(".env."),
                f"请仅放入必要源码，移除 {key}",
            )
            if stat.S_ISDIR(mode):
                items.append([key + "/"])
                continue
            require(stat.S_ISREG(mode), f"不接受链接或特殊文件 {key}")
            if key == "manifest.json" and manifest_without_id:
                value = checksum({k: v for k, v in read(p).items() if k != "dataset"})
            else:
                with p.open("rb") as f:
                    value = hashlib.file_digest(f, "sha256").hexdigest()
            items.append([key, mode & 0o111, value])
    require(any(len(i) == 3 for i in items), f"空目录 {folder}")
    return checksum(sorted(items))


def checked_copy(src, target, digest):
    require(digest_tree(src) == digest, f"源已变更 {src}")
    require(not target.exists() and not target.is_symlink(), f"目标已存在 {target}")
    shutil.copytree(src, target, symlinks=True)
    require(digest_tree(target) == digest, f"复制时发生变化 {src}")


def snapshot(home, src):
    digest = digest_tree(src)
    target = home / "snapshots" / digest
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=home) as t:
            tmp = Path(t) / "stage"
            checked_copy(src, tmp, digest)
            tmp.rename(target)
    require(digest_tree(target) == digest, f"快照损坏 {digest}")
    return digest


@contextlib.contextmanager
def lock(home):
    require(not home.is_symlink(), ".hl 不能是符号链接")
    for name in ("lock", "snapshots", "state.json", "runs"):
        require(not (home / name).is_symlink(), f"状态目录中不能使用链接 {name}")
    home.mkdir(exist_ok=True, mode=0o700)
    with (home / "lock").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Invalid("本项目已有实验正在运行") from exc
        yield
