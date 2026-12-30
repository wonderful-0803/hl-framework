import json
import sys

key, items = json.load(sys.stdin)
print(json.dumps(key if key in items else None))
