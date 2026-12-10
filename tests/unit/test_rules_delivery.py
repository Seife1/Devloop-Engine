"""Rules must actually reach each editor's agent: files where the editor reads them, and the
MCP `instructions` field everywhere else. Also: editors that cannot get rules must say so."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from learnloop.integrator import LearnLoopIntegrator
from learnloop.mcp.guidance import SERVER_INSTRUCTIONS
from learnloop.server import build_server


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    (home / "AppData" / "Roaming" / "Code" / "User").mkdir(parents=True)
    (home / ".config").mkdir()
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    project = tmp_path / "proj"
    project.mkdir()
    with patch("pathlib.Path.home", return_value=home), \
         patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"), \
         patch.object(LearnLoopIntegrator, "_resolve_codegraph_command", return_value=None):
        yield home, project


def _integrator(project: Path) -> LearnLoopIntegrator:
    return LearnLoopIntegrator(project_root=project, in_repo=False)


def test_vscode_ghost_mode_writes_user_level_copilot_instructions(env):
    home, project = env
    integ = _integrator(project)
    integ.quiet = True
    assert integ.integrate_ide("vscode", force=False)

    f = home / ".copilot" / "instructions" / "learnloop.instructions.md"
    text = f.read_text(encoding="utf-8")
    assert text.startswith('---\napplyTo: "**"\n---')
    assert "codegraph_explore" in text and "track_intent" in text
    assert f in integ.integrated_paths
    assert integ.rules_installed("vscode") == f
    # Must not rewrite the user's settings.json (object setting; a partial merge could drop defaults)
    assert not (home / "AppData" / "Roaming" / "Code" / "User" / "settings.json").exists()


def test_vscode_copilot_file_is_refreshed_on_reintegration(env):
    home, project = env
    f = home / ".copilot" / "instructions" / "learnloop.instructions.md"
    f.parent.mkdir(parents=True)
    f.write_text("---\napplyTo: \"**\"\n---\n\n## LearnLoop (learning companion)\nOLD RULES\n", encoding="utf-8")
    integ = _integrator(project)
    integ.quiet = True
    integ.integrate_ide("vscode", force=False)
    assert "OLD RULES" not in f.read_text(encoding="utf-8")
    assert "codegraph_explore" in f.read_text(encoding="utf-8")


def test_vscode_uninstall_removes_copilot_instructions(env):
    home, project = env
    integ = _integrator(project)
    integ.quiet = True
    integ.integrate_ide("vscode", force=False)
    f = home / ".copilot" / "instructions" / "learnloop.instructions.md"
    assert f.exists()
    integ.uninstall_ide("vscode")
    assert not f.exists()


def test_zed_ghost_mode_writes_personal_agents_md_and_uninstall_strips_it(env):
    home, project = env
    integ = _integrator(project)
    integ.quiet = True
    integ.integrate_ide("zed", force=False)

    rules = LearnLoopIntegrator._get_zed_global_rules_path()
    assert rules.name == "AGENTS.md"
    assert "codegraph_explore" in rules.read_text(encoding="utf-8")
    assert integ.rules_installed("zed") == rules

    integ.uninstall_ide("zed")
    assert not rules.exists() or "LearnLoop" not in rules.read_text(encoding="utf-8")


def test_zed_keeps_users_existing_personal_instructions(env):
    home, project = env
    rules = LearnLoopIntegrator._get_zed_global_rules_path()
    rules.parent.mkdir(parents=True, exist_ok=True)
    rules.write_text("# My own rules\nBe terse.\n", encoding="utf-8")
    integ = _integrator(project)
    integ.quiet = True
    integ.integrate_ide("zed", force=False)
    text = rules.read_text(encoding="utf-8")
    assert "Be terse." in text and "LearnLoop" in text
    integ.uninstall_ide("zed")
    assert "Be terse." in rules.read_text(encoding="utf-8")


def test_antigravity_ghost_mode_returns_visible_notice_even_when_quiet(env):
    home, project = env
    (home / ".gemini").mkdir()
    integ = _integrator(project)
    integ.quiet = True
    integ.integrate_ide("agents", force=False)
    assert any("Antigravity" in n and "--in-repo" in n for n in integ.notices)


def test_run_returns_notices(env):
    home, project = env
    (home / ".gemini").mkdir()
    integ = _integrator(project)
    res = integ.run(["--ide", "agents"], quiet=True)
    assert res["notices"] and "Antigravity" in res["notices"][0]


def test_doctor_helper_reports_missing_rules(env):
    home, project = env
    integ = _integrator(project)
    assert integ.rules_installed("vscode") is None
    assert integ.rules_locations("vscode")
    assert integ.rules_locations("nonexistent-ide") == []


def test_server_sends_instructions_with_core_rules_and_codegraph_line():
    server = build_server()
    assert server.instructions == SERVER_INSTRUCTIONS
    for needle in ("track_intent", "manage_knowledge", "explore_project", "codegraph_explore",
                   "learnloop://instructions/current"):
        assert needle in server.instructions
    # Paid for in tokens every session: keep it small
    assert len(server.instructions) < 2200
