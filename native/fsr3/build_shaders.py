"""Compile actual AMD FSR 3.1.6 interpolation/optical-flow passes to Vulkan SPIR-V.

This is a shader build and reflection step, not a runnable frame-generation payload.
The SPIR-V is validated and capabilities are recorded before driver integration.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
from driver_profile import ps5vk_profile, radv_profile, shader_gaps, ROOT

AMD = ROOT / "third_party" / "fsr3"
FX = AMD / "Kits" / "FidelityFX"



def string(words):
    return struct.pack(f"<{len(words)}I", *words).split(b"\0", 1)[0].decode("utf-8")


def reflect(path):
    data = path.read_bytes()
    words = struct.unpack(f"<{len(data)//4}I", data)
    if words[0] != 0x07230203:
        raise ValueError("Not SPIR-V")
    names, decorations, capabilities, opcodes, local_size = {}, {}, [], Counter(), None
    at = 5
    while at < len(words):
        size, opcode = words[at] >> 16, words[at] & 0xffff
        if not size or at + size > len(words):
            raise ValueError("Malformed SPIR-V instruction")
        args = words[at+1:at+size]
        opcodes[opcode] += 1
        if opcode == 5:  # OpName
            names[args[0]] = string(args[1:])
        elif opcode == 17:  # OpCapability
            capabilities.append(args[0])
        elif opcode == 16 and args[1] == 17:  # OpExecutionMode LocalSize
            local_size = list(args[2:5])
        elif opcode == 71 and args[1] in (33, 34):  # Binding, DescriptorSet
            decorations.setdefault(args[0], {})[args[1]] = args[2]
        at += size
    resources = sorted([
        {"name": names.get(key, str(key)), "binding": deco[33], "set": deco.get(34, 0)}
        for key, deco in decorations.items() if 33 in deco
    ], key=lambda x: (x["set"], x["binding"]))
    if len({(r["set"], r["binding"]) for r in resources}) != len(resources):
        raise ValueError("Descriptor binding collision")
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
            "capabilities": sorted(capabilities), "local_size": local_size,
            "resources": resources, "opcodes": dict(sorted(opcodes.items()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dxc", default="dxc")
    parser.add_argument("--validator", default="spirv-val")
    parser.add_argument("--reflector", default="spirv-cross")
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "build")
    parser.add_argument("--profile", choices=("ps5vk", "ps5-radv"), default="ps5vk")
    parser.add_argument("--radv-source", type=Path, default=ROOT / "toolchain/PS5_Mesa")
    parser.add_argument("--require-compatible", action="store_true",
                        help="Fail if any shader exceeds the chosen driver's advertised profile")
    args = parser.parse_args()
    for tool in (args.dxc, args.validator, args.reflector):
        if not shutil.which(tool):
            parser.error(f"Tool unavailable: {tool}")
    manifest = json.loads((AMD / "source.json").read_text())
    for name, expected in manifest["files"].items():
        if hashlib.sha256((AMD / name).read_bytes()).hexdigest() != expected:
            raise SystemExit(f"AMD source changed: {name}; preserve originals and apply port changes separately")
    args.output.mkdir(parents=True, exist_ok=True)
    # Delete the old success marker first: a failed rebuild must never look successful.
    report_path = args.output / "shaders.json"
    report_path.unlink(missing_ok=True)
    (args.output / "fsr3_spv.h").unlink(missing_ok=True)
    gpu = FX / "framegeneration/fsr3/include/gpu"
    source = FX / "framegeneration/fsr3/internal/shaders"
    try:
        profile = ps5vk_profile() if args.profile == "ps5vk" else radv_profile(args.radv_source)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    passes = sorted(source.glob("ffx_*pass*.hlsl"))
    if len(passes) != 18:
        raise SystemExit(f"Expected 18 AMD compute passes, found {len(passes)}")
    report = {"amd_commit": manifest["commit"], "effect": manifest["effect"],
              "target": "vulkan1.1", "precision": "fp32",
              "driver_profile": profile, "passes": {}}
    for shader in passes:
        name = shader.stem
        spv = args.output / f"{name}.spv"
        cmd = [args.dxc, "-spirv", "-fspv-target-env=vulkan1.1", "-T", "cs_6_0", "-E", "CS",
               "-HV", "2018", "-O3", "-DFFX_GPU=1", "-DFFX_HLSL=1", "-DFFX_HALF=0",
               "-DFFX_SPD_NO_WAVE_OPERATIONS=1", "-DFFX_FRAMEINTERPOLATION_OPTION_INVERTED_DEPTH=1",
               "-fvk-use-dx-layout", "-fvk-t-shift", "0", "0", "-fvk-u-shift", "32", "0",
               "-fvk-b-shift", "64", "0", "-fvk-s-shift", "80", "0",
               "-I", str(gpu), "-I", str(FX / "api/internal/gpu"),
               "-Fo", str(spv), str(shader)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        (args.output / f"{name}.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
        if proc.returncode:
            raise SystemExit(f"{name} failed:\n{proc.stdout}{proc.stderr}")
        subprocess.run([args.validator, "--target-env", "vulkan1.1", str(spv)], check=True)
        details = reflect(spv)
        reflection = json.loads(subprocess.check_output([args.reflector, str(spv), "--reflect"], text=True))
        details["descriptor_counts"] = {
            kind: len(reflection.get(kind, []))
            for kind in ("separate_images", "images", "ssbos", "ubos", "separate_samplers")
        }
        descriptor_types = {
            "separate_images": "VK_DESCRIPTOR_TYPE_SAMPLED_IMAGE",
            "images": "VK_DESCRIPTOR_TYPE_STORAGE_IMAGE",
            "ssbos": "VK_DESCRIPTOR_TYPE_STORAGE_BUFFER",
            "ubos": "VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER",
            "separate_samplers": "VK_DESCRIPTOR_TYPE_SAMPLER",
        }
        descriptors = []
        for kind, vk_type in descriptor_types.items():
            for entry in reflection.get(kind, []):
                descriptor = {"set": entry["set"], "binding": entry["binding"],
                              "name": entry["name"], "type": vk_type}
                for field in ("format", "block_size"):
                    if field in entry:
                        descriptor[field] = entry[field]
                descriptors.append(descriptor)
        descriptors.sort(key=lambda d: (d["set"], d["binding"]))
        if len({(d["set"], d["binding"]) for d in descriptors}) != len(descriptors):
            raise SystemExit(f"Descriptor binding collision in {name}")
        if {(d["set"], d["binding"]) for d in descriptors} != {
            (r["set"], r["binding"]) for r in details["resources"]
        }:
            raise SystemExit(f"SPIR-V and SPIRV-Cross disagree on descriptors in {name}")
        details["descriptors"] = descriptors
        details["driver_gaps"] = shader_gaps(details, profile)
        report["passes"][name] = details
        print(f"Validated {name}: {spv.stat().st_size} bytes", flush=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    blocked = sum(bool(p["driver_gaps"]) for p in report["passes"].values())
    print(f"Validated {len(passes)} AMD passes; {blocked} exceed the {profile['name']} advertised profile: {report_path}")
    if args.require_compatible and blocked:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
