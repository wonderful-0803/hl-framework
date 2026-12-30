import json
import subprocess
import sys
from pathlib import Path

request = json.load(sys.stdin)
manifest = json.loads((Path(request["data"]) / "manifest.json").read_text())
rows = []
for i, (group, key, items, truth) in enumerate(manifest["samples"]):
    value = json.loads(
        subprocess.check_output(
            [sys.executable, "-I", "-B", "lookup.py"],
            input=json.dumps([key, items]).encode(),
            cwd=request["policy"],
        )
    )
    rows.append(
        dict(
            id=str(i),
            group=group,
            metrics={"correct": int(value == truth)},
            ok=value is None or value in items,
            action=value,
            evidence=dict(key=key, items=items),
        )
    )
print(json.dumps(dict(schema=1, rows=rows)))
