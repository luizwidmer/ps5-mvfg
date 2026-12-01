"""Compile actual AMD FSR 3.1.6 interpolation/optical-flow passes to Vulkan SPIR-V.

This is a shader build and reflection step, not a runnable frame-generation payload.
The SPIR-V is validated and capabilities are recorded before driver integration.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[2]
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
    gpu = FX / "framegeneration/fsr3/include/gpu"
    source = FX / "framegeneration/fsr3/internal/shaders"
    driver_source = (ROOT / "driver/ps5vk_physical_device.c").read_text()
    def driver_limit(name):
        match = re.search(rf"\.{name}\s*=\s*(\d+)", driver_source)
        if not match:
            raise SystemExit(f"Cannot find driver limit {name}")
        return int(match.group(1))

    storage_limit = driver_limit("maxPerStageDescriptorStorageImages")
    workgroup_limit = driver_limit("maxComputeWorkGroupInvocations")
    size_match = re.search(r"\.maxComputeWorkGroupSize\s*=\s*\{(\d+),\s*(\d+),\s*(\d+)\}", driver_source)
    if not size_match:
        raise SystemExit("Cannot find driver maxComputeWorkGroupSize")
    workgroup_size_limit = tuple(map(int, size_match.groups()))
    subgroup_basic_only = bool(re.search(r"\.subgroupSupportedOperations\s*=\s*VK_SUBGROUP_FEATURE_BASIC_BIT", driver_source))
    feature_section = driver_source.split("static const struct vk_features ps5vk_features = {", 1)[1].split("};", 1)[0]
    storage_features = {
        49: "shaderStorageImageExtendedFormats",
        55: "shaderStorageImageReadWithoutFormat",
        56: "shaderStorageImageWriteWithoutFormat",
    }
    passes = sorted(source.glob("ffx_*pass*.hlsl"))
    if len(passes) != 18:
        raise SystemExit(f"Expected 18 AMD compute passes, found {len(passes)}")
    report = {"amd_commit": manifest["commit"], "effect": manifest["effect"],
              "target": "vulkan1.1", "precision": "fp32",
              "driver_advertised_storage_image_limit": storage_limit,
              "driver_advertised_workgroup_invocations_limit": workgroup_limit,
              "driver_advertised_workgroup_size_limit": workgroup_size_limit,
              "driver_advertises_only_basic_subgroups": subgroup_basic_only, "passes": {}}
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
        gaps = []
        if details["descriptor_counts"]["images"] > storage_limit:
            gaps.append(f"{details['descriptor_counts']['images']} storage images exceed driver limit {storage_limit}")
        if details["local_size"] is None:
            gaps.append("shader has no reflected LocalSize")
        else:
            invocations = 1
            for axis in details["local_size"]:
                invocations *= axis
            if invocations > workgroup_limit:
                gaps.append(f"{invocations} workgroup invocations exceed driver limit {workgroup_limit}")
            for axis, (size, limit) in enumerate(zip(details["local_size"], workgroup_size_limit)):
                if size > limit:
                    gaps.append(f"workgroup axis {axis} size {size} exceeds driver limit {limit}")
        for capability, feature in storage_features.items():
            if capability in details["capabilities"] and not re.search(rf"\.{feature}\s*=\s*true", feature_section):
                gaps.append(f"{feature} is not advertised by the driver")
        if subgroup_basic_only and any(cap in details["capabilities"] for cap in (61, 63)):
            gaps.append("shader subgroup operations exceed driver-advertised BASIC capability")
        details["driver_gaps"] = gaps
        report["passes"][name] = details
        print(f"Validated {name}: {spv.stat().st_size} bytes", flush=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    blocked = sum(bool(p["driver_gaps"]) for p in report["passes"].values())
    print(f"Validated {len(passes)} AMD passes; {blocked} have current PS5 Vulkan driver gaps: {report_path}")


if __name__ == "__main__":
    main()
