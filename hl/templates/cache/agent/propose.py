"""Small deterministic proposer for testing the loop. No LLM or remote service."""
import json
import sys
from pathlib import Path

feedback=json.load(sys.stdin)
trials=[t for t in feedback["dev"] if t["kind"]=="candidate"]
if not trials:
    first=next(row for row in feedback["dev"][0]["rows"] if row["group"]=="short-scan")
    name="pin"
    hypothesis="缓存填满后不再换入，能避免扫描淘汰热点。"
    probe=first["id"]+" 的短扫描结束后应保留旧热点。"
    reject="若新热点长期无法进入，放弃固定缓存。"
    body="False"
elif any(t.get("result",{}).get("verdict")=="blocked" for t in trials) and not any(t["name"].endswith("-reuse") for t in trials):
    name="reuse"
    hypothesis="重复出现的键值得换入。旧热点都消失后也放开准入。"
    probe="切换组应恢复最后一轮全命中，短扫描组应减少回源。"
    reject="任何尾部退化或总缺失不降。"
    body="key in recent or not any(old in recent for old in lru)"
else:
    name="compact"
    hypothesis="移除旧热点消失后的放行条件，可以在长扫描后保住热点。"
    probe="比较 long-scan 的回源次数和 shift 末轮丢失。"
    reject="出现末轮退化，或不优于保留的版本。"
    body="key in recent"
(Path(feedback["output"])/"policy.py").write_text(
    "def admit(key, lru, recent):\n    return "+body+"\n",encoding="utf-8")
print(json.dumps(dict(name=f"r{feedback['round']}-{name}",hypothesis=hypothesis,probe=probe,reject=reject)))
