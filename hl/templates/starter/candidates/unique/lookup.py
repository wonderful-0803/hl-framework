import json
import sys

key, items = json.load(sys.stdin)
matches = [x for x in items if x.casefold() == key.casefold()]
print(json.dumps(key if key in items else matches[0] if len(matches) == 1 else None))
