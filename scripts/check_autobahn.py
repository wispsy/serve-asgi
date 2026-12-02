"""Fail protocol CI on missing or nonconforming core case results."""

from collections import Counter
import json
from pathlib import Path

report = json.loads(Path("reports/autobahn/servers/index.json").read_text())
cases = report["serve-asgi-core"]
assert len(cases) >= 100, "Incomplete Autobahn core profile"
failures = {}
for name, case in cases.items():
    if case["behavior"] not in ("OK", "INFORMATIONAL") or case["behaviorClose"] not in ("OK", "INFORMATIONAL"):
        failures[name] = {key: case[key] for key in ("behavior", "behaviorClose")}
print(json.dumps({"cases": len(cases), "behavior": dict(Counter(c["behavior"] for c in cases.values())), "failures": failures}, indent=2))
assert not failures, "Autobahn core cases failed; inspect retained JSON/HTML reports"
