"""Tests for safe CodeGraph MCP co-registration (resolver, install, uninstall, agent rule)."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from learnloop.integrator import LearnLoopIntegrator

CG_CMD = ("/fake/codegraph", ["serve", "--mcp"])


@pytest.fixture
def fake_home(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    with patch("pathlib.Path.home", return_value=home):
        yield home


def _integrator(tmp_path: Path) -> LearnLoopIntegrator:
    return LearnLoopIntegrator(project_root=tmp_path, in_repo=False)


def _install(integrator: LearnLoopIntegrator, cfg: Path, resolved=CG_CMD) -> None:
    with patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"), \
         patch.object(LearnLoopIntegrator, "_resolve_codegraph_command", return_value=resolved):
        assert integrator._integrate_json_config(cfg, "cursor", force=False)


def test_rules_include_codegraph_rule_and_stay_thin():
    rules = LearnLoopIntegrator.CANONICAL_RULES
    assert "codegraph_explore" in rules
    assert len(rules.strip().splitlines()) < 25
    assert "briefing" not in rules.lower()
    assert "reconcile" not in rules.lower()


def test_resolver_ignores_npx_when_no_binary(fake_home: Path):
    def which(name):
        return "/usr/bin/npx" if name == "npx" else None

    with patch("shutil.which", side_effect=which):
        assert LearnLoopIntegrator._resolve_codegraph_command() is None


def test_resolver_finds_standalone_binary(fake_home: Path):
    import sys

    bin_name = "codegraph.exe" if sys.platform == "win32" else "codegraph"
    binary = fake_home / ".codegraph" / "bin" / bin_name
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    with patch("shutil.which", return_value=None):
        cmd, args = LearnLoopIntegrator._resolve_codegraph_command()
    assert cmd == str(binary)
    assert args == ["serve", "--mcp"]


def test_install_does_not_overwrite_existing_codegraph_entry(tmp_path: Path, fake_home: Path):
    cfg = tmp_path / "mcp.json"
    user_entry = {"command": "/user/own/codegraph", "args": ["custom"]}
    cfg.write_text(json.dumps({"mcpServers": {"codegraph": user_entry}}), encoding="utf-8")

    _install(_integrator(tmp_path), cfg)

    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["mcpServers"]["codegraph"] == user_entry
    assert "learnloop" in data["mcpServers"]
    assert not LearnLoopIntegrator._owns_codegraph_entry(cfg)


def test_uninstall_leaves_user_owned_codegraph_entry(tmp_path: Path, fake_home: Path):
    cfg = tmp_path / "mcp.json"
    user_entry = {"command": "/user/own/codegraph", "args": ["custom"]}
    cfg.write_text(json.dumps({"mcpServers": {"codegraph": user_entry}}), encoding="utf-8")

    _install(_integrator(tmp_path), cfg)
    assert LearnLoopIntegrator._uninstall_from_json(cfg) is True

    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["mcpServers"] == {"codegraph": user_entry}


def test_install_then_uninstall_removes_entry_it_added(tmp_path: Path, fake_home: Path):
    cfg = tmp_path / "mcp.json"
    _install(_integrator(tmp_path), cfg)

    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["mcpServers"]["codegraph"]["command"] == CG_CMD[0]
    assert LearnLoopIntegrator._owns_codegraph_entry(cfg)

    assert LearnLoopIntegrator._uninstall_from_json(cfg) is True
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert "codegraph" not in data["mcpServers"]
    assert "learnloop" not in data["mcpServers"]
    assert not LearnLoopIntegrator._owns_codegraph_entry(cfg)


def test_no_codegraph_registration_when_binary_missing(tmp_path: Path, fake_home: Path):
    cfg = tmp_path / "mcp.json"
    _install(_integrator(tmp_path), cfg, resolved=None)

    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert "codegraph" not in data["mcpServers"]
    assert LearnLoopIntegrator._read_codegraph_manifest() == []


def test_corrupt_manifest_is_tolerated(fake_home: Path):
    manifest = LearnLoopIntegrator._codegraph_manifest_path()
    manifest.parent.mkdir(parents=True)
    manifest.write_text("not json", encoding="utf-8")
    assert LearnLoopIntegrator._read_codegraph_manifest() == []
