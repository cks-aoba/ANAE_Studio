"""Build and smoke-check the `anae-sdk` wheel (M2.5-15).

Usage (from the repository root):

    python -B scripts/build-python-sdk.py
    python -B scripts/build-python-sdk.py --out dist/python-sdk

The script builds the wheel from `packages/anae-core/python`, prints its path,
sha256 and metadata version, and verifies that the production module catalog is
inside the archive. It does not upload anywhere.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = ROOT / "packages" / "anae-core" / "python"
#: ``dist/`` is git-ignored, so the documented install path is the same for every
#: checkout and does not depend on a task folder under ``work/``.
DEFAULT_OUT = ROOT / "dist" / "python-sdk"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--package-dir", default=str(PACKAGE_DIR))
    args = parser.parse_args()
    package_dir = Path(args.package_dir).resolve()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    # Build from a copy so ``pip wheel`` cannot leave an egg-info/build directory
    # inside the source tree (they showed up as untracked files during M2.5-15b).
    staging = Path(tempfile.mkdtemp(prefix="anae-sdk-build-")) / "src"
    shutil.copytree(
        package_dir, staging,
        ignore=shutil.ignore_patterns("build", "*.egg-info", "__pycache__", "dist"))
    command = [sys.executable, "-B", "-m", "pip", "wheel", "--no-deps",
               "--no-build-isolation", str(staging), "-w", str(out_dir)]
    print("+", " ".join(command))
    completed = subprocess.run(command, cwd=str(ROOT))
    shutil.rmtree(staging.parent, ignore_errors=True)
    if completed.returncode != 0:
        print("wheel build failed", file=sys.stderr)
        return completed.returncode
    wheels = sorted(out_dir.glob("anae_sdk-*.whl"), key=lambda path: path.stat().st_mtime)
    if not wheels:
        print("no anae_sdk wheel was produced", file=sys.stderr)
        return 1
    wheel = wheels[-1]
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        metadata_name = next(name for name in names if name.endswith(".dist-info/METADATA"))
        metadata = archive.read(metadata_name).decode("utf-8")
        version = next((line.split(":", 1)[1].strip() for line in metadata.splitlines()
                        if line.startswith("Version:")), "")
        required = ["anae/__init__.py", "anae/editor.py",
                    "anae_sdk/module-catalog.json", "anae_sdk/__init__.py",
                    "anae_core/core.py"]
        missing = [name for name in required if name not in names]
        if missing:
            print(f"wheel is missing {missing}", file=sys.stderr)
            return 1
    sys.path.insert(0, str(package_dir))
    import anae  # noqa: E402

    if anae.__version__ != version:
        print(f"version mismatch: anae.__version__={anae.__version__} "
              f"wheel={version}", file=sys.stderr)
        return 1
    print(json.dumps({
        "wheel": str(wheel),
        "sha256": digest,
        "version": version,
        "files": len(names),
        "hasCatalog": True,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
