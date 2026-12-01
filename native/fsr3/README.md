# FSR 3.1.6 frame generation port

This directory starts a port of AMD's FSR 3.1.6 frame interpolation to the PS5 Pro. It is a source and shader build milestone; it does **not** produce a console payload yet.

`import_amd.py` imports unmodified, MIT-licensed shader sources from AMD FidelityFX SDK v2.4.0 at commit `7539ae8b6568ad29ed78a753404351daf3b5cca7`. `third_party/fsr3/source.json` records the upstream URL, commit, and SHA-256 for every imported file. The FSR 4 ML frame generator uses signed effect DLLs and supported Radeon drivers, so this port uses the latest open FSR 3 generation that can be adapted to the PS5's Vulkan driver.

Build the shaders on Linux with Microsoft's `dxc`, `spirv-val`, and `spirv-cross` on `PATH`. The legacy ps5vk profile shows the known compatibility gaps:

```sh
python3 native/fsr3/build_shaders.py
```

The command compiles all 18 AMD frame interpolation and optical flow compute passes to Vulkan 1.1 SPIR-V, validates each module, and writes `native/fsr3/build/shaders.json` with entry points, resources, capabilities, hashes, and known gaps against this repository's PS5 Vulkan driver. Generated binaries and the manifest are local build output.

For the PS5 RADV path used by PS5SX2 since 2.60, obtain its pinned Mesa source and require all shader requirements to fit its advertised profile:

```sh
git clone --filter=blob:none --depth 1 --sparse https://github.com/mihawk-99/PS5_Mesa.git toolchain/PS5_Mesa
git -C toolchain/PS5_Mesa sparse-checkout set src/amd/vulkan
python3 native/fsr3/build_shaders.py --profile ps5-radv --require-compatible
python3 native/fsr3/embed_shaders.py
```

`driver_profile.py` refuses any PS5_Mesa revision other than `75238ae4db3249803df3deeba47340f6de27962e`, the revision pinned by PS5SX2's RADV build. It reads the actual RADV physical-device source and its constants rather than assuming limits. On that revision, all 18 passes validate with **zero advertised shader-profile gaps**. This is a source-profile check; it does not create pipelines, link RADV into this module, or prove GPU execution.

`embed_shaders.py` emits the ignored `native/fsr3/build/fsr3_spv.h` from the validated binaries and reflected Vulkan descriptor bindings. `pipelines.cpp` uses that header to create descriptor layouts, pipeline layouts, and all 18 compute pipelines. A host Vulkan smoke test can run on Mesa's llvmpipe:

```sh
g++ -std=c++20 -O2 -Wall -Wextra -Werror -Inative/fsr3/build -Inative/fsr3 \
    native/fsr3/pipelines.cpp native/fsr3/host_pipeline_test.cpp -lvulkan -o native/fsr3/build/host_pipeline_test
native/fsr3/build/host_pipeline_test
```

The test created all 18 pipelines on llvmpipe. The same `pipelines.cpp` compiled with the PS5 payload SDK's `prospero-clang++` using `-Wall -Wextra -Werror`. These checks do not dispatch frames or test PS5 RADV pipeline creation.

The same pinned RADV source and PS5SX2 patch were built locally with `ps5/radv/build-radv.sh` and PS5_Vulkan's pinned SDK setup. The ignored local artifact is `toolchain/radv/lib/libvulkan_radeon.ps5.a`; its SHA-256 is `1b11c1758adbec63c524c7bdce22a1c30adff00490554dcc40ae019aca2dc545`. `toolchain/radv/PROVENANCE.txt` records the Mesa, SDK, and patch revisions. The build used PS5SX2 commit `6ca7271e90ae0b7907d602fdd2543ba1796edfb6`, PS5_Vulkan commit `7f492b4c6f67a4e8c8c67a4272cfeef22abea9cc`, and PS5_Mesa commit `75238ae4db3249803df3deeba47340f6de27962e`. This is an archive build, not an injected FSR module.

## Runtime work before a console payload

The module still links ps5vk. That driver advertises `maxPerStageDescriptorStorageImages = 4`; AMD's two inpainting pyramid passes each bind 12 storage images, and the luminance pyramid uses 7. Six passes use 256 threads per workgroup while ps5vk advertises a limit of 128 invocations (three also exceed its 128-thread X-axis limit). Some shaders require storage-image extended formats or read/write without a declared format, which ps5vk does not advertise. One optical-flow shader emits subgroup arithmetic while ps5vk advertises only `VK_SUBGROUP_FEATURE_BASIC_BIT`. The build manifest lists these gaps per pass. The RADV source profile clears these known shader limits without changing AMD's algorithms or inflating ps5vk's claims. The module must next link PS5 RADV, allocate AMD's intermediate images, bind the game color, depth and motion vectors, dispatch the passes in AMD's order, and present generated frames through this project's existing frame pacing path. A successful source-profile check does not prove those shaders can execute on a console.

The target console is a PS5 Pro on firmware 10.01 running game version 01.002.002. Neither the original v0.5 payload nor this FSR port has yet loaded frame generation on that exact setup; the previous loader log stopped before the game launched because `Lossless.dll` was absent.
