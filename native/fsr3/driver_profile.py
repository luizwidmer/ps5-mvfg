"""Read the source-backed PS5 Vulkan profiles used by the FSR shader audit.

This checks advertised shader requirements, not pipeline creation or execution.
The RADV profile is pinned to the PS5_Mesa revision PS5SX2's RADV build uses.
"""
import hashlib
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
RADV_REVISION = "75238ae4db3249803df3deeba47340f6de27962e"
STORAGE_FEATURES = {
    49: "shaderStorageImageExtendedFormats",
    55: "shaderStorageImageReadWithoutFormat",
    56: "shaderStorageImageWriteWithoutFormat",
}
KNOWN_CAPABILITIES = {1, *STORAGE_FEATURES, 61, 63}


def match_int(source, pattern, label):
    match = re.search(pattern, source)
    if not match:
        raise ValueError(f"Cannot establish {label} from driver source")
    return int(match.group(1))


def match_size(source, label):
    match = re.search(rf"\.{label}\s*=\s*\{{(\d+),\s*(\d+),\s*(\d+)\}}", source)
    if not match:
        raise ValueError(f"Cannot establish {label} from driver source")
    return tuple(int(value) for value in match.groups())


def features(source):
    section = source.split("static const struct vk_features ps5vk_features = {", 1)[1].split("};", 1)[0]
    return {name: bool(re.search(rf"\.{name}\s*=\s*true", section)) for name in STORAGE_FEATURES.values()}


def ps5vk_profile():
    source_path = ROOT / "driver/ps5vk_physical_device.c"
    source = source_path.read_text()
    return {
        "name": "ps5vk",
        "source": str(source_path.relative_to(ROOT)),
        "source_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
        "storage_image_limit": match_int(source, r"\.maxPerStageDescriptorStorageImages\s*=\s*(\d+)", "storage images"),
        "workgroup_invocations_limit": match_int(source, r"\.maxComputeWorkGroupInvocations\s*=\s*(\d+)", "workgroup invocations"),
        "workgroup_size_limit": match_size(source, "maxComputeWorkGroupSize"),
        "storage_features": features(source),
        "subgroup_arithmetic": bool(re.search(r"\.subgroupSupportedOperations\s*=.*?VK_SUBGROUP_FEATURE_ARITHMETIC_BIT", source, re.S)),
    }


def radv_profile(checkout):
    checkout = Path(checkout).resolve()
    try:
        revision = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"PS5_Mesa checkout unavailable: {checkout}") from exc
    if revision != RADV_REVISION:
        raise ValueError(f"PS5_Mesa revision {revision} is not pinned PS5SX2 revision {RADV_REVISION}")
    source_path = checkout / "src/amd/vulkan/radv_physical_device.c"
    constants_path = checkout / "src/amd/vulkan/radv_constants.h"
    dirty = subprocess.check_output(
        ["git", "-C", str(checkout), "status", "--porcelain", "--",
         "src/amd/vulkan/radv_physical_device.c", "src/amd/vulkan/radv_constants.h"], text=True
    )
    if dirty.strip():
        raise ValueError("Pinned PS5_Mesa profile source has local edits")
    source = source_path.read_text()
    constants = constants_path.read_text()
    # PS5SX2's patch does not modify these physical-device fields. Refuse if
    # this source revision changes: the calculation below must be re-audited.
    if not re.search(r"\.maxPerStageDescriptorStorageImages\s*=\s*max_descriptor_set_size", source):
        raise ValueError("RADV storage-image limit expression changed")
    size_function = source.split("radv_max_descriptor_set_size()", 1)[1].split("static uint32_t", 1)[0]
    size_function = re.sub(r"/\*.*?\*/", "", size_function, flags=re.S)
    size_function = re.sub(r"\s+", "", size_function)
    if size_function != "{return((1ull<<31)-16*MAX_DYNAMIC_BUFFERS-MAX_INLINE_UNIFORM_BLOCK_SIZE*MAX_INLINE_UNIFORM_BLOCK_COUNT)/(32+32+32+64+64);}":
        raise ValueError("RADV descriptor-set size calculation changed")
    macro = lambda name: match_int(constants, rf"#define {name}\s+(\d+)(?:ull)?(?:\s|$)", name)
    dynamic_buffers = macro("MAX_DYNAMIC_UNIFORM_BUFFERS") + macro("MAX_DYNAMIC_STORAGE_BUFFERS")
    inline_size_match = re.search(r"#define MAX_INLINE_UNIFORM_BLOCK_SIZE\s+\((\d+)ull \* (\d+) \* (\d+)\)", constants)
    if not inline_size_match:
        raise ValueError("RADV inline uniform block size changed")
    inline_size = 1
    for factor in inline_size_match.groups():
        inline_size *= int(factor)
    storage_limit = ((1 << 31) - 16 * dynamic_buffers - inline_size * macro("MAX_INLINE_UNIFORM_BLOCK_COUNT")) // 224
    feature_names = {name: bool(re.search(rf"\.{name}\s*=\s*true", source)) for name in STORAGE_FEATURES.values()}
    subgroup_properties = source.split(".subgroupSupportedOperations =", 1)[1].split(",", 1)[0]
    return {
        "name": "ps5-radv",
        "source": f"PS5_Mesa {revision}:src/amd/vulkan/radv_physical_device.c",
        "source_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
        "storage_image_limit": storage_limit,
        "workgroup_invocations_limit": match_int(source, r"\.maxComputeWorkGroupInvocations\s*=\s*(\d+)", "workgroup invocations"),
        "workgroup_size_limit": match_size(source, "maxComputeWorkGroupSize"),
        "storage_features": feature_names,
        "subgroup_arithmetic": "VK_SUBGROUP_FEATURE_ARITHMETIC_BIT" in subgroup_properties,
    }


def shader_gaps(details, profile):
    gaps = []
    images = details["descriptor_counts"]["images"]
    if images > profile["storage_image_limit"]:
        gaps.append(f"{images} storage images exceed driver limit {profile['storage_image_limit']}")
    local_size = details["local_size"]
    if local_size is None:
        gaps.append("shader has no reflected LocalSize")
    else:
        invocations = 1
        for size in local_size:
            invocations *= size
        if invocations > profile["workgroup_invocations_limit"]:
            gaps.append(f"{invocations} workgroup invocations exceed driver limit {profile['workgroup_invocations_limit']}")
        for axis, (size, limit) in enumerate(zip(local_size, profile["workgroup_size_limit"])):
            if size > limit:
                gaps.append(f"workgroup axis {axis} size {size} exceeds driver limit {limit}")
    for capability in details["capabilities"]:
        if capability not in KNOWN_CAPABILITIES:
            gaps.append(f"SPIR-V capability {capability} has not been audited")
        if capability in STORAGE_FEATURES and not profile["storage_features"][STORAGE_FEATURES[capability]]:
            gaps.append(f"{STORAGE_FEATURES[capability]} is not advertised by the driver")
    if 63 in details["capabilities"] and not profile["subgroup_arithmetic"]:
        gaps.append("shader subgroup arithmetic exceeds driver-advertised capability")
    return gaps
