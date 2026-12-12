"""The release must ship in a safe order and be automatable with or without GitHub Actions."""
import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("publish", ROOT / "scripts" / "publish.py")
pub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pub)


def _labels(**kw):
    return [label for label, _cmd, _cwd in pub.build_plan(**{"skip_tests": False, "skip_build": False, "no_deploy": False, **kw})]


def test_order_is_test_build_binaries_checksums_site():
    labels = _labels()
    idx = {k: next(i for i, l in enumerate(labels) if l.startswith(k)) for k in
           ("Run unit tests", "Build", "Upload learnloop", "Upload checksums", "Build website", "Deploy")} \
        if any(l.startswith("Upload learnloop") for l in labels) else None
    if idx is None:  # no staged binary in a clean checkout: placeholder asset name is still an upload step
        idx = {k: next(i for i, l in enumerate(labels) if l.startswith(k)) for k in
               ("Run unit tests", "Build +", "Upload <binary", "Upload checksums", "Build website", "Deploy")}
    vals = list(idx.values())
    assert vals == sorted(vals), idx


def test_skip_flags_and_no_deploy():
    labels = _labels(skip_tests=True, skip_build=True, no_deploy=True)
    assert not any(l.startswith(("Run unit", "Build", "Deploy")) for l in labels)
    assert any(l.startswith("Upload checksums") for l in labels)


def test_workflow_publishes_to_r2_only_when_secrets_exist_and_checksums_go_last():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["publish"]
    assert "CLOUDFLARE_API_TOKEN" in job["env"]
    steps = job["steps"]
    names = [s.get("name", "") for s in steps]
    cf = [s for s in steps if "R2" in s.get("name", "") or "website" in s.get("name", "") or "Merge checksums" in s.get("name", "")]
    assert len(cf) == 3 and all("CLOUDFLARE_API_TOKEN" in s["if"] for s in cf)
    up = next(s for s in steps if s.get("name", "").startswith("Upload binaries"))
    assert up["run"].index("learnloop-*") < up["run"].index("checksums.txt")
    assert names.index("Build and deploy website") > names.index(up["name"])
