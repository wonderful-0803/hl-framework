"""Call one synchronous or async Python function on one public input."""

import asyncio
import importlib
import importlib.util
import inspect
import json
import sys
from pathlib import Path

source, symbol = sys.argv[1:]
path = Path(source)
sys.path.insert(0, str(Path.cwd()))
if len(path.parts) > 1 and all(p.isidentifier() for p in path.with_suffix("").parts):
    module = importlib.import_module(".".join(path.with_suffix("").parts))
else:
    spec = importlib.util.spec_from_file_location("hl_candidate", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
if Path(module.__file__).resolve() != path.resolve():
    raise ValueError("导入的模块与目标文件不符")
call = getattr(module, symbol)
value = call(*json.load(sys.stdin))
if inspect.isawaitable(value):
    value = asyncio.run(value)
print(json.dumps(value, ensure_ascii=False, allow_nan=False))
