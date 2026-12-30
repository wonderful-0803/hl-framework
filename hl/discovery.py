"""A bounded read-only inventory. Never load project modules or execute commands."""

from __future__ import annotations

import ast
import os
import re
import stat
from collections import Counter
from pathlib import Path

from .io import inside, read, require, sha

SKIP = set(
    """
node_modules vendor target dist build coverage __pycache__ out generated third_party deps
site-packages env venv bin obj packages-cache data fixtures datasets models checkpoints artifacts
private secrets credentials gold golden hidden holdout heldout sealed evaluation gate acceptance
""".split()
)
SENSITIVE = re.compile(
    r"(^|[./_-])(secret[s]?|password[s]?|credential[s]?|token[s]?|api[_-]?key[s]?|id_rsa|private[_-]?key|hold[_-]?out|held[_-]?out|sealed|blind|hidden|gate)([./_-]|$)",
    re.I,
)
EXTENSIONS = set(
    "py js mjs cjs ts tsx jsx go rs java c cpp cc h hpp kt cs swift rb php scala lua dart ex exs vue sh".split()
)
MANIFESTS = {
    "pyproject.toml",
    "requirements.txt",
    "package.json",
    "go.mod",
    "Cargo.toml",
    "pom.xml",
    "CMakeLists.txt",
    "build.gradle",
    "Makefile",
    "Gemfile",
    "composer.json",
    "deno.json",
}
TEST = re.compile(r"(^|/)(__tests__|tests?|specs?)(/|$)|(^|/)(tests?|spec)[_.-]|[._-](test|spec)s?\.", re.I)
TYPES = {
    "排序与检索": (
        "rank",
        "score",
        "search",
        "select",
        "sort",
        "suggest",
        "retrieve",
        "match",
        "relevance",
        "recommend",
        "rerank",
        "topk",
        "lookup",
    ),
    "分派与取舍": (
        "choose",
        "decide",
        "route",
        "pick",
        "dispatch",
        "assign",
        "schedule",
        "allocate",
        "plan",
        "prefer",
        "prioritize",
        "resolve",
        "admit",
        "accept",
        "fallback",
        "strategy",
        "policy",
    ),
    "复用与重试": (
        "cache",
        "evict",
        "retry",
        "timeout",
        "backoff",
        "expire",
        "prefetch",
        "throttle",
        "dedup",
        "reuse",
        "limit",
        "batch",
    ),
    "输入处理": (
        "parse",
        "normalize",
        "validate",
        "classify",
        "detect",
        "filter",
        "convert",
        "extract",
        "format",
        "merge",
        "split",
        "transform",
        "canonicalize",
    ),
}
FUNCTIONS = [
    re.compile(r"\b(?:fn|function|func|def|fun)\s+(?:\([^)]*\)\s*)?([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\("),
    re.compile(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::[^=]+)?=>"
    ),
    re.compile(r"^(?:[\w.<>*&\[\]:,]+\s+)*([A-Za-z_$][\w$]*)\s*\([^;]*\)\s*(?:const\s*)?(?::[^{]+)?\s*\{"),
]


BLOCKED = {".git", ".hl-lab", ".ssh", ".gnupg", ".env", "node_modules", "__pycache__", ".venv"}


def source_file(root, name):
    path = inside(root, name)
    require(path.relative_to(root).as_posix() == name and "\\" not in name, "清单路径必须为标准相对路径")
    require(
        not any(p in BLOCKED or p.startswith(".env") or SENSITIVE.search(p) for p in Path(name).parts)
        and path.suffix.lower() not in {".p12", ".key", ".pem", ".pfx", ".jks"},
        "不能将敏感文件加入策略或测试",
    )
    require(
        path.is_file() and path.stat().st_size <= 8 * 1024 * 1024, f"需要小于等于 8 MiB 的常规文件 {name}"
    )
    return path


def source_status(root, lab, remaining):
    """Check scoped files of an auto-created lab. Never follow project links."""
    try:
        path = inside(root, lab + "/onboard.json")
        if not path.is_file() or path.stat().st_size > 512 * 1024:
            return "unknown"
        records = read(path)["files"]
        if not isinstance(records, dict) or not records or len(records) > 512:
            return "unknown"
        for name, meta in records.items():
            p = source_file(root, name)
            remaining[0] -= p.stat().st_size
            if remaining[0] < 0:
                return "unknown"
            if p.stat().st_mode & 0o111 != meta["executable"] or sha(p.read_bytes()) != meta["sha256"]:
                return "changed"
        return "match"
    except (ValueError, TypeError, KeyError, OSError, RecursionError):
        return "unavailable"


def excluded(name):
    return name.startswith(".") or name.lower() in SKIP or bool(SENSITIVE.search(name))


def words(name):
    return set(re.findall("[a-z0-9]+", re.sub("([a-z0-9])([A-Z])", r"\1 \2", name).lower()))


def definitions(source, ext):
    if ext == "py":
        try:
            tree = ast.parse(source)
        except (SyntaxError, RecursionError, ValueError):
            return
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("__"):
                decisions = sum(
                    isinstance(x, (ast.If, ast.IfExp, ast.Match, ast.BoolOp, ast.comprehension))
                    for x in ast.walk(node)
                )
                yield node.name, node.lineno, decisions
        return
    for lineno, line in enumerate(source.splitlines(), 1):
        text = line.strip()[:420]
        if not text or text.startswith(("#", "//", "/*", "*", "return ")):
            continue
        for pattern in FUNCTIONS:
            match = pattern.search(text)
            if match and match[1] not in {
                "if",
                "for",
                "while",
                "switch",
                "catch",
                "constructor",
                "map",
                "filter",
                "then",
            }:
                yield match[1], lineno, 0
                break


def existing(root):
    def real(p):
        return not p.is_symlink() and p.is_file()

    found = ["."] if real(root / "hl.json") else []
    labs = root / ".hl-lab"
    if not labs.is_symlink() and labs.is_dir():
        found.extend(
            p.relative_to(root).as_posix()
            for p in sorted(labs.iterdir())
            if not p.is_symlink() and p.is_dir() and real(p / "hl.json")
        )
    return found


def scan(root, limit=12):
    require(root.is_dir() and 1 <= limit <= 100, "请指定有效项目和 1–100 的返回条数")
    manifests, tests, sources, candidates = [], [], [], []
    labs = existing(root)
    langs = Counter()
    total, used, truncated = 0, 0, False
    for folder, dirs, files in os.walk(root, followlinks=False):
        path = Path(folder)
        if path != root and "hl.json" in files and {"judge", "baseline", "data"} <= set(dirs):
            if not (path / "hl.json").is_symlink():
                labs.append(path.relative_to(root).as_posix())
            dirs[:] = []
            continue
        if path == root and "." in labs:
            dirs[:] = [d for d in dirs if d not in ("judge", "candidates", "agent")]
        dirs[:] = sorted(d for d in dirs if not excluded(d) and not (path / d).is_symlink())
        for f in sorted(files):
            total += 1
            if total > 25000:
                truncated = True
                break
            p = path / f
            if excluded(f) or p.is_symlink():
                continue
            rel = p.relative_to(root).as_posix()
            if f in MANIFESTS or f == "AGENTS.md":
                manifests.append(rel)
            ext = p.suffix.lower()[1:]
            if ext not in EXTENSIONS or f.endswith((".min.js", ".d.ts", "_pb2.py")):
                continue
            if TEST.search(rel):
                tests.append(rel)
                continue
            try:
                info = p.lstat()
                if not stat.S_ISREG(info.st_mode):
                    continue
                if (
                    info.st_size > 256 * 1024
                    or used + info.st_size > 16 * 1024 * 1024
                    or len(sources) >= 2000
                ):
                    truncated = True
                    continue
                used += info.st_size
                src = p.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            sources.append(rel)
            langs[ext] += 1
            for name, line, branches in definitions(src, ext):
                parts = words(name)
                family = next((k for k, v in TYPES.items() if parts.intersection(v)), None)
                if not family and not branches:
                    continue
                candidates.append(
                    dict(
                        file=rel,
                        line=line,
                        symbol=name,
                        decision=family or "条件分支",
                        branches=branches,
                        priority=(6 if family else 0) + min(branches, 3),
                    )
                )
        if total > 25000:
            break
    by_word = {}
    for t in tests:
        for w in words(Path(t).stem) - {"test", "tests", "spec", "index", "main"}:
            by_word.setdefault(w, []).append(t)
    for c in candidates:
        keys = (words(Path(c["file"]).stem) | words(c["symbol"])) - {"index", "main"}
        related = sorted({t for k in keys for t in by_word.get(k, [])[:4]})
        c["related_tests"] = related[:4]
        if related:
            c["priority"] += 3
    candidates.sort(key=lambda c: (-c["priority"], c["file"], c["line"]))
    remaining = [16 * 1024 * 1024]
    status = {lab: source_status(root, lab, remaining) for lab in labs[:32] if lab != "."}
    return dict(
        source_status=status,
        schema=1,
        state="existing" if labs else ("review" if candidates else "inspect"),
        experiments=labs,
        languages=dict(langs),
        source_count=len(sources),
        truncated=truncated,
        manifests=manifests[:45],
        tests=tests[:40],
        test_count=len(tests),
        candidates=candidates[:limit],
        source_examples=sources[:12],
        next="优先核对已有实验。阅读函数、调用方、契约与测试，选择一处可反馈决策。静态线索不构成评分依据。",
    )
