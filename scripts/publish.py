#!/usr/bin/env python3
"""One command to ship a release without GitHub Actions.

    python scripts/publish.py                 # test -> build binary -> upload to R2 -> build + deploy site -> verify
    python scripts/publish.py --dry-run       # print the plan, change nothing
    python scripts/publish.py --skip-tests    # you just ran them
    python scripts/publish.py --skip-build    # reuse release/ from a previous scripts/release_local.py run
    python scripts/publish.py --no-deploy     # upload binary only (no website build/deploy)

Auth: either `npx wrangler login` once, or set CLOUDFLARE_API_TOKEN (needs Workers Scripts: Edit and
Workers R2 Storage: Edit) for unattended use. Order matters: the binary goes up before checksums.txt, and
the site deploys last, so users never see a checksum for a file that is not there yet.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RELEASE = ROOT / "release"
WEBSITE = ROOT / "website"
BUCKET = "learnloop-releases"
SITE = "https://learnloop.seife.workers.dev"

Step = tuple[str, list[str], Path]


def _npx() -> str:
    return shutil.which("npx") or "npx"


def _npm() -> str:
    return shutil.which("npm") or "npm"


def release_assets() -> list[Path]:
    """Binaries in release/ (never checksums.txt, which must be uploaded last)."""
    return sorted(p for p in RELEASE.glob("learnloop-*") if p.is_file())


def build_plan(*, skip_tests: bool, skip_build: bool, no_deploy: bool) -> list[Step]:
    steps: list[Step] = []
    if not skip_tests:
        steps.append(("Run unit tests", [sys.executable, "-m", "pytest", "tests/unit", "-q"], ROOT))
    if not skip_build:
        steps.append(("Build + self-check binary, stage release/", [sys.executable, "scripts/release_local.py"], ROOT))
    for asset in release_assets() or [RELEASE / "<binary from release/>"]:
        steps.append((
            f"Upload {asset.name} to R2",
            [_npx(), "wrangler", "r2", "object", "put", f"{BUCKET}/{asset.name}", "--file", str(asset), "--remote"],
            WEBSITE,
        ))
    steps.append((
        "Upload checksums.txt to R2 (after the binaries)",
        [_npx(), "wrangler", "r2", "object", "put", f"{BUCKET}/checksums.txt",
         "--file", str(RELEASE / "checksums.txt"), "--remote"],
        WEBSITE,
    ))
    if not no_deploy:
        steps.append(("Build website (syncs installers)", [_npm(), "run", "build"], WEBSITE))
        steps.append(("Deploy website + download Worker", [_npx(), "wrangler", "deploy"], WEBSITE))
    return steps


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_live() -> list[str]:
    """Compare what users will download against what was just built. Returns problems (empty = OK)."""
    problems: list[str] = []
    local = (RELEASE / "checksums.txt").read_text(encoding="utf-8")
    live = urllib.request.urlopen(f"{SITE}/dl/checksums.txt", timeout=30).read().decode("utf-8")
    if live.strip() != local.strip():
        problems.append("live /dl/checksums.txt differs from release/checksums.txt (CDN cache lasts up to 5 minutes)")
    expected = {}
    for line in local.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            expected[parts[1].lstrip("*").strip()] = parts[0]
    for asset in release_assets():
        digest = _sha256_bytes(urllib.request.urlopen(f"{SITE}/dl/{asset.name}", timeout=300).read())
        if digest != expected.get(asset.name):
            problems.append(f"live {asset.name} hash {digest[:12]}... does not match checksums.txt")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-tests", action="store_true")
    ap.add_argument("--skip-build", action="store_true")
    ap.add_argument("--no-deploy", action="store_true")
    args = ap.parse_args(argv)

    steps = build_plan(skip_tests=args.skip_tests, skip_build=args.skip_build, no_deploy=args.no_deploy)
    for i, (label, cmd, cwd) in enumerate(steps, 1):
        print(f"[{i}/{len(steps)}] {label}\n      {' '.join(cmd)}   (in {cwd.name})")
        if args.dry_run:
            continue
        if subprocess.run(cmd, cwd=cwd).returncode != 0:
            sys.stderr.write(f"\nFAILED at step {i}: {label}. Nothing after it was run.\n")
            return 1
        if label.startswith("Build + self-check"):
            # The plan was made before the build existed; re-plan the upload steps against what was staged.
            rest = build_plan(skip_tests=True, skip_build=True, no_deploy=args.no_deploy)
            steps[i:] = rest
    if args.dry_run:
        print("\n(dry run: nothing was changed)")
        return 0
    if args.no_deploy:
        print("\nUploaded. Site not deployed (--no-deploy).")
        return 0
    problems = verify_live()
    if problems:
        sys.stderr.write("\nPublished, but verification found problems:\n  - " + "\n  - ".join(problems) + "\n")
        return 2
    print("\nPublished and verified: live checksums and binaries match this build.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
