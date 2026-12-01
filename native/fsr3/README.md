# FSR 3.1.6 frame generation port

This branch starts a port of AMD's FSR 3.1.6 frame interpolation to the PS5 Pro. It is a source and shader build milestone; it does **not** produce a console payload yet.

`import_amd.py` imports unmodified, MIT-licensed shader sources from AMD FidelityFX SDK v2.4.0 at commit `7539ae8b6568ad29ed78a753404351daf3b5cca7`. `third_party/fsr3/source.json` records the upstream URL, commit, and SHA-256 for every imported file. The FSR 4 ML frame generator uses signed effect DLLs and supported Radeon drivers, so this port uses the latest open FSR 3 generation that can be adapted to the PS5's Vulkan driver.

Build the shaders on Linux with Microsoft's `dxc`, `spirv-val`, and `spirv-cross` on `PATH`:

```sh
python3 native/fsr3/build_shaders.py
```

The command compiles all 18 AMD frame interpolation and optical flow compute passes to Vulkan 1.1 SPIR-V, validates each module, and writes `native/fsr3/build/shaders.json` with entry points, resources, capabilities, hashes, and known gaps against this repository's PS5 Vulkan driver. Generated binaries and the manifest are local build output.

## Driver work before a console payload

The current driver advertises `maxPerStageDescriptorStorageImages = 4`; AMD's two inpainting pyramid passes each bind 12 storage images, and the luminance pyramid uses 7. Six passes use 256 threads per workgroup while the driver advertises a limit of 128 invocations (three also exceed its 128-thread X-axis limit). Some shaders require storage-image extended formats or read/write without a declared format, which the driver does not advertise. One optical-flow shader emits subgroup arithmetic while the driver advertises only `VK_SUBGROUP_FEATURE_BASIC_BIT`. The build manifest lists these gaps per pass. A successful SPIR-V compile does not prove those shaders can execute through the driver. The next driver work is to validate and implement the needed descriptor, workgroup, storage-image, and subgroup operations on a console. The full runtime must then allocate AMD's intermediate images, bind the game color, depth and motion vectors, dispatch the passes in AMD's order, and present generated frames through this project's existing frame pacing path.

The target console is a PS5 Pro on firmware 10.01 running game version 01.002.002. Neither the original v0.5 payload nor this branch has yet loaded frame generation on that exact setup; the previous loader log stopped before the game launched because `Lossless.dll` was absent.
