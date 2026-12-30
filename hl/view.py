"""Human and machine-facing views. state.json is authoritative."""

from __future__ import annotations

from importlib.resources import files

from .io import encode
from .model import budget, leader

WORDS = dict(
    open="开发中",
    starting="建立基线",
    frozen="已冻结",
    testing="验收中",
    accepted="验收通过",
    rejected="验收未通过",
    closed="已结束",
    inconclusive="证据不足",
    baseline="基线",
    better="改善",
    blocked="违反约束",
    invalid="基线无效",
    simpler="平分次指标改善",
    unchanged="持平",
    worse="退步",
    insufficient="未达阈值",
    running="执行中",
    error="执行出错",
    done="已完成",
)


def brief(j):
    r = j.current
    best = leader(r)
    return dict(
        round=r["number"],
        phase=r["phase"],
        stable=j.state["stable"],
        leader=best["name"] if best else None,
        frozen=r.get("frozen"),
        dev_only=r["spec"]["gate"].get("missing", False),
        budget=budget(r),
    )


def line(t, spec):
    metric = spec["config"]["objective"]["key"]
    res = t.get("result", {})
    verdict = res.get("verdict", t["status"])
    score = res.get("totals", {}).get(metric, "—")
    fails = sum(x["blocked"] for x in res.get("groups", {}).values())
    return f"{t['id']}  {t['kind']}  {t['name']}  {WORDS[verdict]}  {metric}={score}  违约={fails}  {t.get('seconds', 0):.3f}s"


def markdown(j):
    r = j.current
    cfg = r["spec"]["config"]
    b = brief(j)
    stable = (b["stable"] or {}).get("name", "无")
    best = b["leader"] or "无"
    reserved = 0 if r["spec"]["gate"].get("missing") else 2
    available = max(0, min(b["budget"]["remaining_candidates"], b["budget"]["remaining_calls"] - reserved))
    suggestion = {
        "open": f"可再试 {available} 个候选。查看 context，按开发证据选择 trial、freeze 或 close。",
        "frozen": "先核实冻结版本。accept 只运行一次。也可 close 放弃验收。",
        "starting": "检查中断，必要时 recover。",
        "testing": "验收组已消耗，请执行 recover。",
    }
    if r["spec"]["gate"].get("missing"):
        suggestion["open"] = "仅开发实验。查看 context，运行 trial，使用 first 收尾。不会晋级。"
    lines = [
        f"# {cfg['name']} · HL",
        "",
        cfg["goal"],
        "",
        f"第 {r['number']} 轮 · {WORDS[r['phase']]}　稳定版 {stable}　开发领先 {best}",
        f"主指标 {cfg['objective']['key']} ({cfg['objective']['direction']})。"
        f"已预约 {b['budget']['calls']} 次评测，累计记录 {b['budget']['seconds']} s。",
        "",
        suggestion.get(r["phase"], "下一轮准备未用数据并执行 start --gate 新组名。稳定版只存入实验库。"),
        "",
        "本文件自动生成。长期记录使用 note，代码恢复使用 restore stable 新目录。",
        "",
    ]
    for q in reversed(j.state["rounds"]):
        lines.extend(
            [
                f"## 第 {q['number']} 轮 · {WORDS[q['phase']]}",
                "",
                f"协议 {q['contract'][:12]}，开发组 {q['spec']['dev']['dataset']}，验收组 {q['spec']['gate']['dataset']}。",
                "",
            ]
        )
        for t in q["trials"]:
            lines.append("- " + line(t, q["spec"]))
            for field in ("hypothesis", "probe", "reject", "error"):
                if field in t:
                    lines.append("  - " + t[field].replace("\n", " ")[:360])
            if t.get("result", {}).get("changes") and t["split"] == "dev":
                clues = sorted(t["result"]["changes"], key=lambda x: (not bool(x["broken"]), x["gain"]))
                lines.append("  - 分歧样本 " + "、".join(z["id"] for z in clues[:4]))
        lines.extend(["", q.get("reason", ""), ""])
    lines.append("## 待迁移验证的经验")
    for note in j.state["notes"]:
        lines.extend(
            [
                "",
                f"- 第 {note['round']} 轮 · " + note["trigger"],
                "  - " + note["check"],
                "  - " + note["boundary"],
                "  - " + note["counterexample"],
            ]
        )
    return "\n".join(lines) + "\n"


def html(j):
    template = files("hl").joinpath("report.html").read_text("utf-8")
    payload = dict(state=j.state, status=brief(j), words=WORDS)
    return template.replace("/*DATA*/", encode(payload).replace("<", "\\u003c").replace(">", "\\u003e"))
