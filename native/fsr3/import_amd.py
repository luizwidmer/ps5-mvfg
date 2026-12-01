"""Import the pinned, unmodified AMD shader sources; no proprietary binaries."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "7539ae8b6568ad29ed78a753404351daf3b5cca7"
URL = "https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK"
PATHS = [
    "Kits/FidelityFX/api/internal/gpu",
    "Kits/FidelityFX/framegeneration/fsr3/include/gpu",
    "Kits/FidelityFX/framegeneration/fsr3/internal/shaders",
    "Kits/FidelityFX/docs/license.md",
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    actual = subprocess.check_output(
        ["git", "-C", str(args.checkout), "rev-parse", "HEAD"], text=True
    ).strip()
    if actual != COMMIT:
        raise SystemExit(f"Expected AMD commit {COMMIT}, found {actual}")
    names = subprocess.check_output(
        ["git", "-C", str(args.checkout), "ls-tree", "-r", "--name-only", COMMIT, "--", *PATHS],
        text=True,
    ).splitlines()
    dest = ROOT / "third_party" / "fsr3"
    hashes = {}
    for name in names:
        # Read committed blobs, independent of checkout edits and Windows CRLF conversion.
        data = subprocess.check_output(["git", "-C", str(args.checkout), "show", f"{COMMIT}:{name}"])
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        hashes[name] = hashlib.sha256(data).hexdigest()
    (dest / "source.json").write_text(json.dumps({
        "repository": URL, "commit": COMMIT, "tag": "v2.4.0",
        "effect": "FSR Frame Generation 3.1.6", "files": hashes,
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Imported {len(hashes)} AMD source files at {COMMIT}")


if __name__ == "__main__":
    main()
