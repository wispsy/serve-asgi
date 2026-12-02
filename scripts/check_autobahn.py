"""Fail protocol CI on missing or nonconforming core case results."""

from collections import Counter
import json
from pathlib import Path

report = json.loads(Path("reports/autobahn/servers/index.json").read_text())
cases = report["serve-asgi-core"]
assert len(cases) >= 100, "Incomplete Autobahn core profile"
# Official cases permit dropping a queued valid echo when later invalid input
# fails the connection. Keep this exact reviewed set, and require clean closure.
permitted_echo_ordering = {"3.2", "3.3", "4.1.3", "4.1.4", "4.2.3", "4.2.4", "5.15"}
failures = {}
for name, case in cases.items():
    accepted = case["behavior"] in ("OK", "INFORMATIONAL") or name in permitted_echo_ordering and case["behavior"] == "NON-STRICT"
    if not accepted or case["behaviorClose"] not in ("OK", "INFORMATIONAL"):
        failures[name] = {key: case[key] for key in ("behavior", "behaviorClose")}
print(json.dumps({"cases": len(cases), "behavior": dict(Counter(c["behavior"] for c in cases.values())), "failures": failures}, indent=2))
assert not failures, "Autobahn core cases failed; inspect retained JSON/HTML reports"
