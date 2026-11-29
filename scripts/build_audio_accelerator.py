#!/usr/bin/env python3
"""Build the optional dependency-free Rust DSP and install it for this Python."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main():
    manifest = Path(__file__).resolve().parents[1] / "native/cubase_dsp/Cargo.toml"
    target_dir = manifest.parent / "target"
    subprocess.run(
        ["cargo", "build", "--manifest-path", str(manifest), "--target-dir", str(target_dir),
         "--release", "--locked", "--offline"],
        check=True,
    )
    library = {
        "darwin": "libcubase_dsp.dylib",
        "win32": "cubase_dsp.dll",
    }.get(sys.platform, "libcubase_dsp.so")
    install_dir = Path(sys.prefix) / "libexec"
    install_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=install_dir) as staging:
        staged = Path(staging) / library
        shutil.copy2(target_dir / "release" / library, staged)
        installed = install_dir / library
        os.replace(staged, installed)
    print(installed)


if __name__ == "__main__":
    main()
