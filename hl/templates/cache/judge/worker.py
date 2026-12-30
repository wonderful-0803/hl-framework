"""Each call passes only what was known before the admission decision."""
import importlib.util
import json
import sys

spec=importlib.util.spec_from_file_location("candidate", sys.argv[1])
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
for line in sys.stdin:
    key,resident,recent=json.loads(line)
    print(json.dumps(module.admit(key,tuple(resident),tuple(recent))), flush=True)
