#!/usr/bin/env python3
"""Adapt the reviewed Fennec 162 build scripts; never build toolchains."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import yaml

ROOT = Path(__file__).resolve().parents[1]
AUDIT, WORK = [Path(p).resolve() for p in sys.argv[1:]]
SRCLIB = WORK / "srclib"
FENNEC = WORK / "fennecbuild"
TOOL_ONLY = {"wasi-sdk", "llvm", "llvm_android", "toolchain-utils"}
BROWSER = {"MozFennec", "MozAppServices", "MozGlean", "MozGleanAS", "UnifiedPushAC", "gmscore"}

def run(*args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True)

def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Unexpected upstream shape: {old}")
    return text.replace(old, new)

def cut(text, start, end, new=""):
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError(f"Unexpected upstream block: {start}")
    left, right = text.index(start), text.index(end)
    if left >= right:
        raise ValueError("Reversed upstream block")
    return text[:left] + new + text[right:]

def checkout(name, ref):
    definition = AUDIT / "srclibs" / f"{name}.yml"
    data = yaml.safe_load(definition.read_text())
    if data == "MozGlean.yml" and name == "MozGleanAS":
        data = yaml.safe_load((AUDIT / "srclibs/MozGlean.yml").read_text())
    if not isinstance(data, dict) or data["RepoType"] != "git":
        raise ValueError(f"Unsupported srclib {name}")
    url = data["Repo"]
    if not url.startswith("https://"):
        raise ValueError(f"Unexpected source URL {url}")
    destination = SRCLIB / name
    destination.mkdir()
    run("git", "init", "-q", cwd=destination)
    run("git", "remote", "add", "origin", url, cwd=destination)
    # Recipe references are either exact commits or release tags. Fetch tags
    # into the local tag namespace: microG derives Maven versions with
    # git describe and git rev-list, which require a real refs/tags entry.
    is_commit = bool(re.fullmatch(r"[a-f0-9]{40}", ref))
    fetch_ref = ref if is_commit else f"refs/tags/{ref}:refs/tags/{ref}"
    run("git", "fetch", "--depth=1", "origin", fetch_ref, cwd=destination)
    run("git", "checkout", "--detach", "FETCH_HEAD", cwd=destination)
    if not is_commit:
        run("git", "describe", "--tags", "--exact-match", "HEAD", cwd=destination)
    if name == "gmscore":
        tag = subprocess.check_output(["git", "describe", "--tags", "--abbrev=0", "--match=v[0-9]*"], cwd=destination, text=True).strip()
        count = subprocess.check_output(["git", "rev-list", "--count", f"{tag}..HEAD"], cwd=destination, text=True).strip()
        if tag != ref or count != "0":
            raise ValueError(f"Unexpected microG version metadata: {tag}, {count}")
        run("git", "show-ref", "--abbrev=7", "--head", "HEAD", cwd=destination)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=destination, text=True).strip()
    if re.fullmatch(r"[a-f0-9]{40}", ref) and sha != ref:
        raise ValueError(f"Source commit mismatch {name}")
    if name == "MozAppServices":
        run("git", "submodule", "update", "--init", "--depth=1", cwd=destination)
    elif data.get("Prepare"):
        raise ValueError(f"Unreviewed source preparation: {name}")
    return {"url": url, "ref": ref, "commit": sha}

def main():
    WORK.mkdir(parents=True, exist_ok=True)
    SRCLIB.mkdir()
    shutil.copytree(AUDIT / "fennecbuild", FENNEC, ignore=shutil.ignore_patterns(".git"))
    recipe = json.loads((AUDIT / "build-entry.json").read_text())
    refs = dict(item.split("@", 1) for item in recipe["srclibs"])
    if set(refs) != BROWSER | TOOL_ONLY:
        raise ValueError("Upstream dependency list changed; review first")
    # Keep path placeholders for paths.sh, but do not download compiler sources.
    for name in sorted(TOOL_ONLY):
        (SRCLIB / name).mkdir()
    provenance = {}
    for name in sorted(BROWSER):
        provenance[name] = checkout(name, refs[name])
    (WORK / "sources.json").write_text(json.dumps(provenance, indent=2) + "\n")

    pre = FENNEC / "prebuild.sh"
    build = FENNEC / "build.sh"
    p = pre.read_text()
    p = cut(p, 'pushd "$wasi"\n', '#\n# GeckoView\n')
    p = cut(p, '# Patch the LLVM source code\n', '# Fail on use of prebuilt binary\nsed -i \'s|https://github.com|hxxps://github.com|\' python/mozboot/mozboot/android.py\n')
    # Only allow binary bootstrap of tools; leave Nimbus's browser-artifact
    # restriction and all liberation/privacy patches intact.
    p = replace(p, "# Fail on use of prebuilt binary\nsed -i 's|https://github.com|hxxps://github.com|' python/mozboot/mozboot/android.py\n", "")
    p = replace(p, 'ac_add_options --with-java-bin-path="/usr/lib/jvm/java-25-openjdk-amd64/bin"', 'ac_add_options --with-java-bin-path="$JAVA_HOME/bin"')
    p = replace(p, 'ac_add_options --with-wasi-sysroot="$wasi/build/sysroot/install/share/wasi-sysroot"', 'ac_add_options --with-wasi-sysroot="$MOZBUILD_STATE_PATH/sysroot-wasm32-wasi"\nac_add_options --with-libclang-path="$MOZBUILD_STATE_PATH/clang/lib"')
    for binary in ("clang", "clang++", "llvm-strip"):
        p = replace(p, f'$llvm/build/stage1/clang/bin/{binary}"', f'$MOZBUILD_STATE_PATH/clang/bin/{binary}"')
    p = replace(p, "mk_add_options MOZ_OBJDIR=@TOPSRCDIR@/obj", "ac_add_options --disable-debug-symbols\nac_add_options --disable-lto\nac_add_options RUSTC_OPT_LEVEL=2\nmk_add_options MOZ_OBJDIR=@TOPSRCDIR@/obj\nmk_add_options MOZ_MAKE_FLAGS=-j1")
    pre.write_text(p)
    b = build.read_text()
    b = cut(b, "# Set up Android SDK for GeckoView\n", "# Build microG libraries\n", """# SDK, Rust, cbindgen, Clang and WASI are supplied as binaries.
test -x "$MOZBUILD_STATE_PATH/clang/bin/clang"
test -d "$MOZBUILD_STATE_PATH/sysroot-wasm32-wasi"
command -v cbindgen
cbindgen --version

""")
    b = replace(b, './mach build\n', './mach build -j1\n')
    b = replace(b, '/usr/lib/jvm/java-21-openjdk-amd64', '$JAVA_HOME_21_X64')
    b = replace(b, '/usr/lib/jvm/java-17-openjdk-amd64', '$JAVA_HOME_17_X64')
    # F-Droid builds the A-S browser libraries from source; CI=true would
    # silently skip their local native dependency preparation.
    b = replace(b, './libs/verify-android-environment.sh', 'env -u CI ./libs/verify-android-environment.sh')
    build.write_text(b)
    for path in (pre, build):
        run("bash", "-n", str(path))
    if any(x in b for x in ("build-clang.py", "cargo install", "cmake --build build/sysroot", 'pushd "$llvm"')):
        raise ValueError("Toolchain compilation remains")
    for patch in ("m-c-liberate.patch", "gecko-liberate.patch", "a-c-liberate.patch", "fenix-liberate.patch"):
        if patch not in p:
            raise ValueError(f"Missing liberation patch {patch}")

if __name__ == "__main__":
    main()
