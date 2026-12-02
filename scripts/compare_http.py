"""Compare the supported foundation wire profile with the pinned development server."""

import argparse
import asyncio
from importlib.metadata import version
import json
from pathlib import Path

from http_profile import exercise


async def compare():
    own = await exercise()
    reference = await exercise("uvicorn")
    assert own == reference, {"serve-asgi": own, "reference": reference}
    return {"reference": f"uvicorn {version('uvicorn')}", "matching_cases": own}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(asyncio.run(compare()), indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report)
    print(report, end="")
