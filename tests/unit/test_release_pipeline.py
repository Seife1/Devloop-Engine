"""The release workflow and the installers must agree, or users silently get the slow path.

History: every release run failed (billing lock), the Intel macOS leg waited 24h for a retired
`macos-13` runner and, via `needs: build`, blocked publishing for every platform, and the Windows
installer swallowed the resulting 404 and fell back to a source install without saying why.
"""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
SETUP_SH = (ROOT / "setup.sh").read_text(encoding="utf-8")
SETUP_PS1 = (ROOT / "setup.ps1").read_text(encoding="utf-8")
MATRIX = WORKFLOW["jobs"]["build"]["strategy"]["matrix"]["include"]


def test_every_asset_the_installers_download_is_built_by_the_workflow():
    built = {m["asset_name"] for m in MATRIX}
    wanted = set(re.findall(r'ASSET_NAME="(learnloop-[\w.-]+)"', SETUP_SH))
    wanted |= set(re.findall(r'\$assetName = "(learnloop-[\w.-]+)"', SETUP_PS1))
    assert wanted, "installers reference no release assets"
    assert wanted <= built, f"installers download assets the workflow never builds: {wanted - built}"


def test_every_built_asset_is_reachable_by_some_installer():
    built = {m["asset_name"] for m in MATRIX}
    referenced = set(re.findall(r"learnloop-[\w.-]+", SETUP_SH + SETUP_PS1))
    assert built <= referenced, f"workflow builds assets no installer downloads: {built - referenced}"


def test_no_retired_runner_labels():
    labels = [m["os"] for m in MATRIX]
    assert "macos-13" not in labels  # retired; jobs waited 24h for a runner that never came
    assert all("latest" not in os_ or os_ == "windows-latest" for os_ in labels), (
        "pin Linux/macOS images: a moving -latest changes the glibc/OS the binary is built against"
    )


def test_jobs_cannot_hang_for_a_day():
    assert WORKFLOW["jobs"]["build"]["timeout-minutes"] <= 60
    assert WORKFLOW["jobs"]["publish"]["timeout-minutes"] <= 60


def test_one_failed_platform_does_not_block_publishing_the_others():
    publish = WORKFLOW["jobs"]["publish"]
    assert publish["needs"] == "build"
    assert "!cancelled()" in publish["if"]
    steps = " ".join(str(s) for s in publish["steps"])
    assert "Require at least one binary" in steps  # but never publish an empty release


def test_binaries_are_smoke_tested_before_upload():
    names = [s.get("name", "") for s in WORKFLOW["jobs"]["build"]["steps"]]
    assert "Smoke test binary" in names
    assert names.index("Smoke test binary") < names.index("Upload Binary Artifact")


@pytest.mark.parametrize("script", [SETUP_SH, SETUP_PS1], ids=["setup.sh", "setup.ps1"])
def test_installers_verify_checksums_and_explain_the_fallback(script: str):
    assert "checksums.txt" in script
    assert "checksum mismatch" in script
    assert "Installing from source instead" in script
    assert "git is required" in script
    assert "LEARNLOOP_RELEASE_BASE" in script  # mirrors / air-gapped installs / tests


def test_workflow_publishes_a_checksums_file():
    steps = " ".join(str(s) for s in WORKFLOW["jobs"]["publish"]["steps"])
    assert "checksums.txt" in steps and "sha256sum" in steps
