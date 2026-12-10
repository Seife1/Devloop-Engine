"""Free (no-CI) release path: local build -> R2 -> website /dl/, verified by the installers."""
import hashlib
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("release_local", ROOT / "scripts" / "release_local.py")
rl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rl)

SETUP_SH = (ROOT / "setup.sh").read_text(encoding="utf-8")
SETUP_PS1 = (ROOT / "setup.ps1").read_text(encoding="utf-8")


def test_asset_names_match_what_installers_download():
    wanted = set(re.findall(r'learnloop-(?:linux|darwin|windows)-[\w.]+', SETUP_SH + SETUP_PS1))
    names = {
        rl.asset_name("win32", "AMD64"),
        rl.asset_name("linux", "x86_64"),
        rl.asset_name("darwin", "arm64"),
        rl.asset_name("darwin", "x86_64"),
    }
    assert names == wanted or names >= wanted


def test_checksums_merge_keeps_other_platforms(tmp_path):
    other = "a" * 64
    merged = rl.merge_checksums(f"{other}  learnloop-linux-x64\n", "learnloop-windows-x64.exe", "b" * 64)
    assert f"{other}  learnloop-linux-x64" in merged
    assert "b" * 64 + "  learnloop-windows-x64.exe" in merged
    again = rl.merge_checksums(merged, "learnloop-windows-x64.exe", "c" * 64)
    assert again.count("learnloop-windows-x64.exe") == 1 and "c" * 64 in again


def test_sha256(tmp_path):
    f = tmp_path / "x"
    f.write_bytes(b"abc")
    assert rl.sha256(f) == hashlib.sha256(b"abc").hexdigest()


def test_installers_default_to_website_not_github():
    for text in (SETUP_SH, SETUP_PS1):
        assert "learnloop.seife.workers.dev/dl" in text
        assert "releases/latest/download" not in text


def test_worker_blocks_path_traversal_and_serves_r2():
    js = (ROOT / "website" / "worker" / "index.js").read_text(encoding="utf-8")
    assert "env.RELEASES.get" in js and "SAFE_KEY" in js and "env.ASSETS.fetch" in js
