"""Protocol v1. Process failures are distinct from hard constraint failures."""

from __future__ import annotations

import math

from .io import checksum, encode, label, require

DIRECTIONS = {"min": -1, "max": 1}


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def validate(c):
    require(isinstance(c, dict) and c.get("schema") == 1, "需要 hl.json schema 1")
    required = {"schema", "name", "goal", "command", "objective", "budget", "guards"}
    require(
        required <= c.keys() <= required | {"env", "tie", "min_gain", "description"},
        f"配置字段错误 {sorted(c.keys())}",
    )
    for k in ["name", "goal"]:
        require(isinstance(c[k], str) and c[k].strip(), f"缺少 {k}")
    cmd = c["command"]
    require(
        isinstance(cmd, list) and cmd and all(isinstance(x, str) and x for x in cmd),
        "command 必须是参数数组",
    )
    for role in ("objective", "tie"):
        if role not in c:
            continue
        m = c[role]
        require(
            isinstance(m, dict) and m.keys() == {"key", "direction"} and m["direction"] in DIRECTIONS,
            f"错误的 {role}",
        )
        label(m["key"])
    require(c.get("tie", {}).get("key") != c["objective"]["key"], "目标与平局指标应不同")
    require(number(c.get("min_gain", 0)) and c.get("min_gain", 0) >= 0, "min_gain 应为非负数")
    require(isinstance(c["guards"], dict), "guards 需要逐例约束")
    for k, v in c["guards"].items():
        label(k)
        require(v in ("same", "min", "max"), "guard 只接受 same / min / max")
    budget = c["budget"]
    require(
        isinstance(budget, dict) and budget.keys() == {"candidates", "calls", "timeout_s", "jobs"},
        "budget 需要 candidates、calls、timeout_s、jobs",
    )
    for k, v in budget.items():
        require(type(v) is int and v > 0, f"无效预算 {k}")
    require(budget["calls"] >= 4 and budget["jobs"] <= 32, "至少 4 次评测，最大并发 32")
    require(isinstance(c.get("env", []), list), "env 必须是允许传给评测器的环境变量名列表")
    for k in c.get("env", []):
        label(k)
    return c


def normalize(raw, cfg, expected, private=False):
    """Keep only public evidence. Gate outcomes retain scores under opaque IDs."""
    require(
        isinstance(raw, dict) and raw.keys() == {"schema", "rows"} and raw["schema"] == 1,
        "评测输出需要 schema 和 rows",
    )
    rows = raw["rows"]
    require(isinstance(rows, list) and len(rows) == expected and expected > 0, "样本数与清单不符")
    required = set(cfg["guards"]) | {cfg["objective"]["key"]}
    if "tie" in cfg:
        required.add(cfg["tie"]["key"])
    seen, output, keys = set(), [], None
    for row in rows:
        required_fields = {"id", "ok", "metrics"}
        require(
            isinstance(row, dict)
            and required_fields <= row.keys() <= required_fields | {"group", "action", "evidence"},
            "无效逐例字段",
        )
        key = row["id"]
        require(isinstance(key, str) and 0 < len(key) <= 256 and key not in seen, "缺失或重复样本标识")
        seen.add(key)
        group = row.get("group", "all")
        require(isinstance(group, str) and group and type(row["ok"]) is bool, "分组或 ok 错误")
        m = row["metrics"]
        require(isinstance(m, dict) and required <= m.keys(), "指标不完整")
        keys = keys or set(m)
        require(m.keys() == keys and all(number(x) for x in m.values()), "非有限数或指标结构变化")
        for metric in m:
            label(metric)
        if private:
            row = {"id": checksum(key), "group": checksum(group), "ok": row["ok"], "metrics": m}
        else:
            row = dict(row, group=group)
        output.append(row)
    encode(output)
    return sorted(output, key=lambda r: r["id"])


def totals(rows):
    result = {k: math.fsum(r["metrics"][k] for r in rows) for k in rows[0]["metrics"]}
    require(all(number(x) for x in result.values()), "累计指标溢出")
    return result


def compare(base, rows, cfg):
    """An absolute gate (ok) and per-case guards precede optimization."""
    summary = totals(rows)
    result = dict(n=len(rows), totals=summary, failed=sum(not r["ok"] for r in rows))
    if base is None:
        return dict(result, verdict="invalid" if result["failed"] else "baseline")
    require(
        len(base) == len(rows) and base[0]["metrics"].keys() == rows[0]["metrics"].keys(),
        "对照样本或指标不匹配",
    )
    obj = cfg["objective"]
    key, sign = obj["key"], DIRECTIONS[obj["direction"]]
    group, delta = {}, []
    for a, b in zip(base, rows, strict=True):
        require(a["id"] == b["id"] and a["group"] == b["group"], "样本或分组与基线不符")
        am, bm = a["metrics"], b["metrics"]
        broken = []
        if not b["ok"]:
            broken.append("ok")
        for k, mode in cfg["guards"].items():
            if am[k] != bm[k] if mode == "same" else (bm[k] - am[k]) * DIRECTIONS[mode] < 0:
                broken.append(k)
        change = (bm[key] - am[key]) * sign
        item = group.setdefault(b["group"], dict(better=0, worse=0, same=0, blocked=0, actions=0))
        item["better" if change > 0 else "worse" if change < 0 else "same"] += 1
        item["blocked"] += int(bool(broken))
        changed = a.get("action") != b.get("action")
        item["actions"] += int(changed)
        if broken or changed or am != bm:
            delta.append(dict(id=b["id"], gain=change, broken=broken, action_changed=changed))
    prior = totals(base)
    gain = sign * (summary[key] - prior[key])
    tie = cfg.get("tie")
    second = (summary[tie["key"]] - prior[tie["key"]]) * DIRECTIONS[tie["direction"]] if tie else 0
    if any(not r["ok"] for r in base):
        verdict = "invalid"
    elif any(x["broken"] for x in delta):
        verdict = "blocked"
    elif gain > 0 and gain >= cfg.get("min_gain", 0):
        verdict = "better"
    elif gain == 0 and second > 0:
        verdict = "simpler"
    else:
        verdict = "unchanged" if gain == 0 else ("worse" if gain < 0 else "insufficient")
    return dict(result, gain=gain, tie_gain=second, verdict=verdict, groups=group, changes=delta)


def rank(result):
    return result["gain"], result["tie_gain"]


def improves(result):
    return result["verdict"] in ("better", "simpler")
