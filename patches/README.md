# Browser build resource patches

`rust-thinlto.patch` is adapted from [Cifrolis's rust-thinlto-159.patch](https://github.com/okedokii/cifrolis/blob/main/kit/patches/rust-thinlto-159.patch).
Both original patch contexts match the Firefox 162.0 release source exactly.
Only the environment variable and its default have changed.
Mozilla's release Rust build can still add an explicit `-Clto` independently
of the Cargo profile and the C/C++ LTO switch. This patch suppresses that
flag in the no-LTO baseline and splits the final Gecko Rust library into
16 codegen units. It is checked without fuzz after the upstream Fennec
patches and before compilation.

Keep the conservative single-job/no-LTO baseline until a complete APK
has been verified. Reassess ThinLTO separately, using a single link worker
and a resource-aware fallback as in the main project. No functional
privacy or dependency patches are changed by this patch.
