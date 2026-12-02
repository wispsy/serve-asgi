"""Prepare isolated installed candidate/rollback application qualification profiles."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile

REVISION = "1661b61229f4347e4aee3f62bedcf12c80443654"
ROLLBACK_PACKAGES = {"gunicorn", "uvicorn", "uvicorn-worker", "uvloop"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(*arguments, **options):
    subprocess.run(list(map(str, arguments)), check=True, **options)


def candidate_lock(raw):
    """Keep exact hashes/versions while omitting the independently optional servers."""
    result, selected = [], True
    for line in raw.splitlines(keepends=True):
        match = re.match(r"([A-Za-z0-9_.-]+)==", line)
        if match:
            selected = match[1].lower().replace("_", "-") not in ROLLBACK_PACKAGES
        if selected:
            result.append(line)
    return "".join(result)


def prepare(source, directory, serving_wheel, extra_wheels=()):
    directory.mkdir(parents=True, exist_ok=True)
    actual = subprocess.check_output(["git", "-C", str(source), "rev-parse", REVISION + "^{commit}"], text=True).strip()
    if actual != REVISION:
        raise ValueError("unexpected application revision")
    archive = subprocess.check_output(["git", "-C", str(source), "archive", REVISION])
    extracted = directory / "source"
    if not extracted.exists():
        extracted.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive)) as compressed:
            compressed.extractall(extracted, filter="data")
    web = extracted / "apps/web"
    artifacts = directory / "artifacts"
    with (directory / "application-build.log").open("w") as log:
        run("uv", "build", "--wheel", "--out-dir", artifacts, cwd=extracted, stdout=log, stderr=subprocess.STDOUT)
    application_wheel, = artifacts.glob("prettynb-*.whl")
    selected = directory / "candidate.lock"
    selected.write_text(candidate_lock((web / "requirements.lock").read_text()))
    profiles = {}
    for name, requirements in (("candidate", selected), ("rollback", web / "requirements.lock")):
        environment = directory / name
        python = environment / "bin/python"
        if not python.exists():
            run("uv", "venv", "--python", sys.executable, environment)
        run("uv", "pip", "install", "--python", python, "--require-hashes", "--only-binary=:all:", "-r", requirements)
        run("uv", "pip", "install", "--python", python, "--require-hashes", "--only-binary=:all:", "-r", web / "requirements-storage-build.lock")
        run("uv", "pip", "install", "--python", python, "--require-hashes", "--no-build-isolation", "-r", web / "requirements-storage.lock")
        run("uv", "pip", "install", "--python", python, "--no-deps", application_wheel, serving_wheel, *extra_wheels)
        run("uv", "pip", "check", "--python", python)
        profiles[name] = str(python)
    manifest = {"application_revision": REVISION, "web": str(web), "profiles": profiles,
                "application_wheel": {"file": application_wheel.name, "sha256": digest(application_wheel)},
                "serving_wheel": {"file": serving_wheel.name, "sha256": digest(serving_wheel)},
                "extra_wheels": [{"file": path.name, "sha256": digest(path)} for path in extra_wheels],
                "locks": {path.name: digest(path) for path in (web / "requirements.lock", web / "requirements-storage.lock", selected)}}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--serving-wheel", type=Path, required=True)
    parser.add_argument("--extra-wheel", type=Path, action="append", default=[])
    args = parser.parse_args()
    prepare(args.source.resolve(), args.directory.resolve(), args.serving_wheel.resolve(), tuple(path.resolve() for path in args.extra_wheel))
