#!/usr/bin/env python3
"""Build this machine's standalone binary and stage it for the website's R2 bucket.

No CI needed: run it on Windows, macOS or Linux; each run adds that platform's asset and
refreshes checksums.txt (lines for other platforms are kept). Then upload with the printed
wrangler commands. Asset names match the installers (setup.sh / setup.ps1).
"""
from __future__ import annotations

import hashlib
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUCKET = "learnloop-releases"


def asset_name(system: str | None = None, machine: str | None = None) -> str:
    system = (system or sys.platform).lower()
    machine = (machine or platform.machine()).lower()
    arm = machine in ("arm64", "aarch64")
    if system.startswith("win"):
        return "learnloop-windows-x64.exe"
    if system == "darwin":
        return "learnloop-darwin-arm64" if arm else "learnloop-darwin-x64"
    return "learnloop-linux-x64"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def merge_checksums(existing: str, name: str, digest: str) -> str:
    """Keep other assets' lines, replace this asset's, sorted by name."""
    lines: dict[str, str] = {}
    for line in existing.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and len(parts[0]) == 64:
            lines[parts[1].lstrip("*").strip()] = parts[0]
    lines[name] = digest
    return "".join(f"{lines[k]}  {k}\n" for k in sorted(lines))


def main() -> int:
    out = ROOT / "release"
    out.mkdir(exist_ok=True)
    if "--skip-build" not in sys.argv:
        rc = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_binary.py")], cwd=ROOT).returncode
        if rc != 0:
            sys.stderr.write("Build (or its self-check) failed; nothing staged.\n")
            return rc
    built = ROOT / "dist" / ("learnloop.exe" if sys.platform == "win32" else "learnloop")
    if not built.exists():
        sys.stderr.write(f"{built} not found.\n")
        return 1
    name = asset_name()
    dest = out / name
    shutil.copy2(built, dest)
    sums = out / "checksums.txt"
    old = sums.read_text(encoding="utf-8") if sums.exists() else ""
    sums.write_text(merge_checksums(old, name, sha256(dest)), encoding="utf-8", newline="\n")
    print(f"\nStaged {dest} and {sums}\n\nUpload (once logged in with `npx wrangler login`):")
    for f in (name, "checksums.txt"):
        print(f'  npx wrangler r2 object put {BUCKET}/{f} --file "{out / f}" --remote')
    print("\nUsers then get it from https://learnloop.seife.workers.dev/dl/" + name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
