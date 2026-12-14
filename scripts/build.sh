#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
export FENNEC_WORK="${FENNEC_WORK:?}"
export MOZBUILD_STATE_PATH="$FENNEC_WORK/state"
export MOZ_DISABLE_TELEMETRY=1
export MACH_NO_INTERACTIVE=1
export CARGO_INCREMENTAL=0
export CARGO_BUILD_JOBS=1
# The initial baseline deliberately uses no LTO, as in the main project's
# resource-failure retry. The Rust patch also suppresses Gecko's explicit -Clto.
export FENNEC_LTO=none
export CARGO_PROFILE_RELEASE_LTO=false
export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
export PYTHONUNBUFFERED=1
export CMAKE_BUILD_PARALLEL_LEVEL=2
export ANDROID_SDK="$ANDROID_HOME"
export ANDROID_NDK="$ANDROID_HOME/ndk/30.0.16248370"
export ANDROID_NDK_HOME="$ANDROID_NDK"
export ANDROID_NDK_ROOT="$ANDROID_NDK"
export JAVA_HOME="$JAVA_HOME_25_X64"
export PATH="$ROOT/scripts:$JAVA_HOME/bin:$ANDROID_HOME/cmdline-tools/23.0/bin:$ANDROID_HOME/platform-tools:$PATH"
mkdir -p "$MOZBUILD_STATE_PATH"
export GRADLE_USER_HOME="$FENNEC_WORK/gradle-home"
mkdir -p "$GRADLE_USER_HOME"
cat > "$GRADLE_USER_HOME/gradle.properties" <<EOF
org.gradle.jvmargs=-Xmx4g -Xms256m -XX:MaxMetaspaceSize=1g -XX:+UseParallelGC
org.gradle.daemon=false
org.gradle.parallel=false
org.gradle.tooling.parallel=false
org.gradle.workers.max=2
kotlin.compiler.execution.strategy=in-process
org.gradle.java.installations.paths=$JAVA_HOME_17_X64,$JAVA_HOME_21_X64,$JAVA_HOME_25_X64
org.gradle.java.installations.auto-download=false
EOF
python3 "$ROOT/scripts/inspect_upstream.py" "$ROOT/audit"
python3 "$ROOT/scripts/prepare_build.py" "$ROOT/audit" "$FENNEC_WORK"
python3 - "$ROOT/upstream/toolchains.json" "$MOZBUILD_STATE_PATH" <<'PY'
import hashlib, json, pathlib, subprocess, sys
manifest, dest = map(pathlib.Path, sys.argv[1:])
for item in json.loads(manifest.read_text())["archives"]:
    archive = dest / item["filename"]
    subprocess.run(["curl", "-fL", "--retry", "3", "-o", str(archive), item["url"]], check=True)
    with archive.open("rb") as stream:
        if archive.stat().st_size != item["size_bytes"] or hashlib.file_digest(stream, item["algorithm"]).hexdigest() != item["digest"]:
            raise ValueError("Toolchain checksum mismatch")
    subprocess.run(["tar", "-xf", str(archive), "-C", str(dest)], check=True)
    archive.unlink()
PY
runtime="$MOZBUILD_STATE_PATH/clang/lib/clang/22/lib"
if [[ ! -e "$runtime/wasm32-unknown-wasip1/libclang_rt.builtins.a" ]]; then
    test -f "$runtime/wasi/libclang_rt.builtins-wasm32.a"
    mkdir -p "$runtime/wasm32-unknown-wasip1"
    ln -s ../wasi/libclang_rt.builtins-wasm32.a "$runtime/wasm32-unknown-wasip1/libclang_rt.builtins.a"
fi
"$MOZBUILD_STATE_PATH/clang/bin/clang" --version
rustup toolchain install 1.95.0 --profile minimal
rustup default 1.95.0
rustup target add aarch64-linux-android
# Retrieve cbindgen via the Mozilla source-derived toolchain index, no cargo install.
(
    cd "$MOZBUILD_STATE_PATH"
    "$FENNEC_WORK/srclib/MozFennec/mach" artifact toolchain --from-build linux64-cbindgen --artifact-manifest "$FENNEC_WORK/cbindgen-artifact.json"
)
CBINDGEN=$(find "$MOZBUILD_STATE_PATH/cbindgen" -type f -name cbindgen -print -quit)
test -x "$CBINDGEN"
export CBINDGEN
export PATH="$(dirname "$CBINDGEN"):$PATH"
cbindgen --version
cd "$FENNEC_WORK/fennecbuild"
bash -x prebuild.sh 162.0.0 1620020
# Apply only after all official Fennec patches; reject fuzzy context matches.
(
    cd "$FENNEC_WORK/srclib/MozFennec"
    patch --batch --forward --fuzz=0 --dry-run -p1 < "$ROOT/patches/rust-thinlto.patch"
    patch --batch --forward --fuzz=0 -p1 < "$ROOT/patches/rust-thinlto.patch"
)
bash -x build.sh
shopt -s nullglob
apks=("$FENNEC_WORK"/srclib/MozFennec/obj/gradle/build/mobile/android/fenix/app/outputs/apk/release/app-*-release-unsigned.apk)
test "${#apks[@]}" -eq 1
mkdir -p "$ROOT/dist"
cp "${apks[0]}" "$ROOT/dist/fennec-162.0.0-arm64-unsigned.apk"
"$ANDROID_HOME/build-tools/37.0.0/aapt" dump badging "$ROOT/dist/fennec-162.0.0-arm64-unsigned.apk"
python3 - "$ROOT/dist/fennec-162.0.0-arm64-unsigned.apk" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as apk:
    abis = {n.split("/")[1] for n in apk.namelist() if n.startswith("lib/") and n.endswith(".so")}
    if abis != {"arm64-v8a"}:
        raise ValueError(f"Unexpected architectures: {abis}")
    if "lib/arm64-v8a/libxul.so" not in apk.namelist():
        raise ValueError("No compiled Gecko")
PY
cp "$FENNEC_WORK/sources.json" "$FENNEC_WORK/cbindgen-artifact.json" "$ROOT/audit/resolved-lock.json" "$ROOT/dist/"
(cd "$ROOT/dist" && sha256sum *.apk > SHA256SUMS)
