#!/usr/bin/env python3
"""Retrieve reviewed upstream identity and inventory without executing upstream code."""
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.request
import hashlib
import yaml

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / "upstream/fennec.lock.json").read_text())
OUT = Path(sys.argv[1]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
APP = "org.mozilla.fennec_fdroid"

def run(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, text=True).strip()

def fetch(url, destination):
    with urllib.request.urlopen(url, timeout=90) as response:
        data = response.read()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    return hashlib.sha256(data).hexdigest()

def main():
    revision = LOCK["fdroiddata_commit"]
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Invalid fdroiddata revision")
    base = f"https://gitlab.com/fdroid/fdroiddata/-/raw/{revision}"
    recipe_file = OUT / "recipe.yml"
    recipe_hash = fetch(f"{base}/metadata/{APP}.yml", recipe_file)
    if recipe_hash != LOCK["recipe_sha256"]:
        raise ValueError("Pinned recipe checksum mismatch")
    recipe = yaml.safe_load(recipe_file.read_text())
    matches = [b for b in recipe["Builds"] if int(b["versionCode"]) == LOCK["version_code"]]
    if len(matches) != 1:
        raise ValueError("Expected exactly one ARM64 recipe")
    build = matches[0]
    (OUT / "build-entry.json").write_text(json.dumps(build, indent=2) + "\n")
    print("Selected recipe:", json.dumps(build, indent=2), flush=True)
    if str(build["versionName"]) != LOCK["version"] or build.get("disable"):
        raise ValueError("Recipe version changed or is disabled")
    if build["commit"] != LOCK["fennecbuild_commit"]:
        raise ValueError("Recipe Fennec commit differs from lock; review manually")
    source = OUT / "fennecbuild"
    run("git", "init", str(source))
    run("git", "fetch", "--depth=1", LOCK["fennecbuild_repository"], LOCK["fennecbuild_commit"], cwd=source)
    run("git", "-c", "advice.detachedHead=false", "checkout", "--detach", "FETCH_HEAD", cwd=source)
    if run("git", "rev-parse", "HEAD", cwd=source) != LOCK["fennecbuild_commit"]:
        raise ValueError("Fennec checkout differs from lock")
    definitions = {}
    for entry in build.get("srclibs", []):
        name = entry.split("@", 1)[0].split("/", 1)[0]
        if ":" in name:
            name = name.split(":", 1)[1]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise ValueError(f"Unexpected srclib: {entry}")
        if name not in definitions:
            path = OUT / "srclibs" / f"{name}.yml"
            definitions[name] = fetch(f"{base}/srclibs/{name}.yml", path)
            print(f"=== srclibs/{name}.yml ===\n{path.read_text()}", flush=True)
    for name in ("paths.sh", "prebuild.sh", "build.sh", "README.md"):
        path = source / name
        print(f"=== {name} ===\n{path.read_text()}", flush=True)
    provenance = dict(LOCK, fdroiddata_commit=revision, recipe_sha256=recipe_hash, srclib_sha256=definitions)
    (OUT / "resolved-lock.json").write_text(json.dumps(provenance, indent=2) + "\n")
    print(json.dumps(provenance, indent=2), flush=True)

if __name__ == "__main__":
    main()
