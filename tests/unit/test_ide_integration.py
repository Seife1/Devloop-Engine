import json
import os
from pathlib import Path
from unittest.mock import patch

from learnloop.cli import cmd_init
from learnloop.integrator import LearnLoopIntegrator

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "golden_mcp"

IDE_VARS = [
    "TERM_PROGRAM",
    "VSCODE_PID",
    "VSCODE_CWD",
    "VSCODE_GIT_IPC_HANDLE",
    "CURSOR_TRACE_ID",
    "CURSOR_VERSION",
    "WINDSURF_VERSION",
    "ANTIGRAVITY_AGENT",
    "CLAUDE_CODE",
    "CLAUDE_PROJECT_DIR",
    "ZED_TERM",
]


def clean_ide_env(extra=None):
    env = dict(os.environ)
    for k in list(env.keys()):
        if (
            k in IDE_VARS
            or k.startswith("ANTIGRAVITY_")
            or k.startswith("VSCODE_")
            or k.startswith("CURSOR_")
            or k.startswith("WINDSURF_")
            or k.startswith("CLAUDE_")
        ):
            env.pop(k, None)
    if extra:
        env.update(extra)
    return env


# ---------------------------------------------------------------------------
# 1. IDE Detection Order and Heuristics
# ---------------------------------------------------------------------------


def test_detect_active_ide_env_signals(tmp_path: Path):
    """Env signals take precedence."""
    integrator = LearnLoopIntegrator(project_root=tmp_path)

    with patch.dict(os.environ, clean_ide_env({"VSCODE_PID": "1234"}), clear=True):
        assert integrator.detect_active_ide() == "vscode"
        assert integrator.detect_ide() == ["vscode"]

    with patch.dict(os.environ, clean_ide_env({"CURSOR_TRACE_ID": "c-123"}), clear=True):
        assert integrator.detect_active_ide() == "cursor"
        assert integrator.detect_ide() == ["cursor"]

    with patch.dict(os.environ, clean_ide_env({"WINDSURF_VERSION": "1.0.0"}), clear=True):
        assert integrator.detect_active_ide() == "windsurf"
        assert integrator.detect_ide() == ["windsurf"]

    with patch.dict(os.environ, clean_ide_env({"CLAUDE_CODE": "1"}), clear=True):
        assert integrator.detect_active_ide() == "claude"
        assert integrator.detect_ide() == ["claude"]

    with patch.dict(os.environ, clean_ide_env({"ZED_TERM": "true"}), clear=True):
        assert integrator.detect_active_ide() == "zed"
        assert integrator.detect_ide() == ["zed"]

    with patch.dict(os.environ, clean_ide_env({"ANTIGRAVITY_AGENT": "1"}), clear=True):
        assert integrator.detect_active_ide() == "agents"
        assert integrator.detect_ide() == ["agents"]


def test_detect_marker_vscode_only(tmp_path: Path):
    """When only .vscode exists and no env signals, detect vscode."""
    (tmp_path / ".vscode").mkdir()
    with patch.dict(os.environ, clean_ide_env(), clear=True):
        integrator = LearnLoopIntegrator(project_root=tmp_path)
        assert integrator.detect_ide() == ["vscode"]


def test_detect_marker_cursor_only(tmp_path: Path):
    """When only .cursor or .cursorrules exists and no env signals, detect cursor."""
    (tmp_path / ".cursor").mkdir()
    with patch.dict(os.environ, clean_ide_env(), clear=True):
        integrator = LearnLoopIntegrator(project_root=tmp_path)
        assert integrator.detect_ide() == ["cursor"]


def test_detect_marker_both_cursor_and_vscode_prefers_cursor(tmp_path: Path):
    """When both .cursor and .vscode exist, prefer Cursor."""
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".vscode").mkdir()
    with patch.dict(os.environ, clean_ide_env(), clear=True):
        integrator = LearnLoopIntegrator(project_root=tmp_path)
        assert integrator.detect_ide() == ["cursor"]


def test_detect_marker_cursorrules_and_vscode_prefers_cursor(tmp_path: Path):
    """When .cursorrules and .vscode exist, prefer Cursor."""
    (tmp_path / ".cursorrules").write_text("# rules", encoding="utf-8")
    (tmp_path / ".vscode").mkdir()
    with patch.dict(os.environ, clean_ide_env(), clear=True):
        integrator = LearnLoopIntegrator(project_root=tmp_path)
        assert integrator.detect_ide() == ["cursor"]


def test_detect_no_signals_does_not_guess_vscode(tmp_path: Path):
    """With no env signals and no markers, do NOT guess VS Code. Return empty list."""
    with patch.dict(os.environ, clean_ide_env(), clear=True):
        integrator = LearnLoopIntegrator(project_root=tmp_path)
        assert integrator.detect_ide() == []


def test_detect_deleted_code_in_cwd_heuristic(tmp_path: Path):
    """Cwd folder named 'code' or 'my_code' must NOT falsely trigger VS Code detection."""
    code_dir = tmp_path / "my_code_project"
    code_dir.mkdir()
    with patch.dict(os.environ, clean_ide_env(), clear=True):
        integrator = LearnLoopIntegrator(project_root=code_dir)
        assert integrator.detect_ide() == []


def test_detect_folder_named_cursor_tools_does_not_misdetect(tmp_path: Path):
    """Folder named 'cursor-tools' or 'zed-config' must NOT trigger Cursor or Zed without signals."""
    folder = tmp_path / "cursor-tools"
    folder.mkdir()
    with patch.dict(os.environ, clean_ide_env(), clear=True):
        integrator = LearnLoopIntegrator(project_root=folder)
        assert integrator.detect_ide() == []


def test_init_fails_gracefully_when_no_ide_detected(tmp_path: Path):
    """cmd_init without --ide or signals returns code 1, but STILL installs git hook and DB."""
    (tmp_path / ".git").mkdir()
    with patch.dict(os.environ, clean_ide_env(), clear=True):
        rc = cmd_init(tmp_path)
        assert rc == 1
        # Hook and storage must still be installed despite IDE notice
        assert (tmp_path / ".git" / "hooks" / "post-commit").is_file()


# ---------------------------------------------------------------------------
# 2. Golden-File Schema Tests
# ---------------------------------------------------------------------------


def test_golden_vscode_mcp_config(tmp_path: Path):
    """Generated VS Code MCP JSON matches golden sample."""
    integrator = LearnLoopIntegrator(project_root=tmp_path)
    with patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"):
        cfg = integrator.get_mcp_config("vscode")

    golden = json.loads((FIXTURES_DIR / "vscode_mcp.json").read_text("utf-8"))
    assert cfg == golden


def test_golden_cursor_mcp_config(tmp_path: Path):
    """Generated Cursor MCP JSON matches golden sample."""
    integrator = LearnLoopIntegrator(project_root=tmp_path)
    with patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"):
        cfg = integrator.get_mcp_config("cursor")

    golden = json.loads((FIXTURES_DIR / "cursor_mcp.json").read_text("utf-8"))
    assert cfg == golden


def test_golden_zed_settings_config(tmp_path: Path):
    """Generated Zed context_servers JSON matches golden sample."""
    integrator = LearnLoopIntegrator(project_root=tmp_path)
    with patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"):
        cfg = integrator.get_mcp_config("zed")

    golden = json.loads((FIXTURES_DIR / "zed_settings.json").read_text("utf-8"))
    assert cfg == golden


def test_golden_windsurf_mcp_config(tmp_path: Path):
    """Generated Windsurf MCP JSON matches golden sample."""
    integrator = LearnLoopIntegrator(project_root=tmp_path)
    with patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"):
        cfg = integrator.get_mcp_config("windsurf")

    golden = json.loads((FIXTURES_DIR / "windsurf_mcp.json").read_text("utf-8"))
    assert cfg == golden


def test_golden_claude_desktop_config(tmp_path: Path):
    """Generated Claude Desktop MCP JSON matches golden sample."""
    integrator = LearnLoopIntegrator(project_root=tmp_path)
    with patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"):
        cfg = integrator.get_mcp_config("claude")

    golden = json.loads((FIXTURES_DIR / "claude_desktop_config.json").read_text("utf-8"))
    assert cfg == golden


def test_golden_antigravity_mcp_config(tmp_path: Path):
    """Generated Antigravity MCP JSON matches golden sample."""
    integrator = LearnLoopIntegrator(project_root=tmp_path)
    with patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"):
        cfg = integrator.get_mcp_config("agents")

    golden = json.loads((FIXTURES_DIR / "antigravity_mcp_config.json").read_text("utf-8"))
    assert cfg == golden


# ---------------------------------------------------------------------------
# 3. Structural Constraints (Strict Single Transport, No Hybrids)
# ---------------------------------------------------------------------------


def test_no_config_contains_both_command_and_url(tmp_path: Path):
    """No generated host configuration ever mixes command and url."""
    integrator = LearnLoopIntegrator(project_root=tmp_path)
    for ide in ("vscode", "cursor", "claude", "windsurf", "zed", "agents"):
        cfg = integrator.get_mcp_config(ide)
        root_key = list(cfg.keys())[0]
        entry = cfg[root_key]["learnloop"]
        if "command" in entry and isinstance(entry["command"], dict):
            # Zed nested command object
            assert "url" not in entry
            assert "command" in entry["command"] or "path" in entry["command"]
        else:
            assert "command" in entry
            assert "url" not in entry
            assert "serverUrl" not in entry


def test_vscode_uses_servers_in_mcp_json_never_settings_json(tmp_path: Path):
    """VS Code must use 'servers' in mcp.json and never touch settings.json."""
    (tmp_path / ".git").mkdir()
    integrator = LearnLoopIntegrator(project_root=tmp_path, in_repo=True)
    with patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"):
        integrator.integrate_ide("vscode")

    # .vscode/mcp.json must exist and have "servers"
    mcp_file = tmp_path / ".vscode" / "mcp.json"
    assert mcp_file.is_file()
    data = json.loads(mcp_file.read_text("utf-8"))
    assert "servers" in data
    assert "mcpServers" not in data
    assert data["servers"]["learnloop"] == {
        "type": "stdio",
        "command": "learnloop",
        "args": ["serve"],
    }

    # settings.json must NOT exist or be modified
    assert not (tmp_path / ".vscode" / "settings.json").exists()


def test_merge_preserves_existing_servers_without_clobbering(tmp_path: Path):
    """Writing LearnLoop into an existing config merges into the native key without overwriting peers."""
    cfg_file = tmp_path / "mcp.json"
    existing = {
        "mcpServers": {
            "sqlite": {"command": "uvx", "args": ["mcp-server-sqlite"]},
            "github": {"command": "gh", "args": ["mcp"]},
        }
    }
    cfg_file.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    integrator = LearnLoopIntegrator(project_root=tmp_path)
    with patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"):
        integrator._integrate_json_config(cfg_file, "cursor", force=False)

    data = json.loads(cfg_file.read_text("utf-8"))
    assert "sqlite" in data["mcpServers"]
    assert "github" in data["mcpServers"]
    assert "learnloop" in data["mcpServers"]
    assert data["mcpServers"]["learnloop"]["args"] == ["serve"]


# ---------------------------------------------------------------------------
# 4. Rules Placement & Ghost Mode Verification
# ---------------------------------------------------------------------------


def test_rules_land_where_host_reads_them(tmp_path: Path):
    """Rules files only land in paths the detected hosts actually load."""
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()

    fake_cursor_mcp = fake_home / ".cursor" / "mcp.json"
    fake_claude_cfg = fake_home / ".config" / "Claude" / "claude_desktop_config.json"
    fake_windsurf_mcp = fake_home / ".codeium" / "windsurf" / "mcp_config.json"
    fake_zed_cfg = fake_home / ".config" / "zed" / "settings.json"
    fake_ag_mcp = fake_home / ".gemini" / "config" / "mcp_config.json"

    with patch("pathlib.Path.home", return_value=fake_home), \
         patch.object(LearnLoopIntegrator, "_get_cursor_global_config_path", return_value=fake_cursor_mcp), \
         patch.object(LearnLoopIntegrator, "_get_claude_desktop_config_path", return_value=fake_claude_cfg), \
         patch.object(LearnLoopIntegrator, "_get_windsurf_global_config_path", return_value=fake_windsurf_mcp), \
         patch.object(LearnLoopIntegrator, "_get_zed_global_config_path", return_value=fake_zed_cfg), \
         patch.object(LearnLoopIntegrator, "_get_antigravity_global_config_path", return_value=fake_ag_mcp):

        integrator = LearnLoopIntegrator(project_root=tmp_path, in_repo=False)

        # 1. Cursor: writes ~/.cursor/rules/learnloop.mdc
        integrator.integrate_ide("cursor")
        assert (fake_home / ".cursor" / "rules" / "learnloop.mdc").is_file()

        # 2. Claude: writes ~/.claude/CLAUDE.md
        integrator.integrate_ide("claude")
        assert (fake_home / ".claude" / "CLAUDE.md").is_file()

        # 3. Windsurf: writes memories/global_rules.md
        integrator.integrate_ide("windsurf")
        assert (fake_home / ".codeium" / "windsurf" / "memories" / "global_rules.md").is_file()

        # 4. Antigravity: writes ~/.gemini/config/mcp_config.json only when ~/.gemini exists (does NOT write unread global rules)
        (fake_home / ".gemini").mkdir()
        integrator.integrate_ide("agents")
        assert not (fake_home / ".gemini" / "antigravity" / "rules").exists()
        assert fake_ag_mcp.is_file()

        # 5. No fake ~/.learnloop/rules/AGENTS.md target
        assert not (fake_home / ".learnloop" / "rules" / "AGENTS.md").exists()


def test_antigravity_ghost_mode_skips_when_gemini_missing(tmp_path: Path):
    """Antigravity ghost writes happen ONLY if ~/.gemini already exists."""
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()

    with patch("pathlib.Path.home", return_value=fake_home):
        integrator = LearnLoopIntegrator(project_root=tmp_path, in_repo=False)
        integrator.integrate_ide("agents")
        assert not (fake_home / ".gemini").exists()


def test_vscode_ghost_mode_installs_user_level_copilot_rules_only(tmp_path: Path):
    """VS Code in ghost mode writes the rules to Copilot's user-level instructions folder
    (~/.copilot/instructions is a default VS Code instructions location, see
    https://code.visualstudio.com/docs/agents/reference/ai-settings). Nothing goes into the repo,
    ~/.learnloop/rules, or the user's settings.json."""
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    fake_vsc_mcp = fake_home / ".config" / "Code" / "User" / "mcp.json"

    with patch("pathlib.Path.home", return_value=fake_home), \
         patch.object(LearnLoopIntegrator, "_get_vscode_user_mcp_paths", return_value=[fake_vsc_mcp]):
        integrator = LearnLoopIntegrator(project_root=project, in_repo=False)
        integrator.integrate_ide("vscode")

        assert fake_vsc_mcp.is_file()
        copilot_file = fake_home / ".copilot" / "instructions" / "learnloop.instructions.md"
        assert copilot_file.is_file()
        assert "LearnLoop" in copilot_file.read_text(encoding="utf-8")
        assert not (fake_home / ".learnloop" / "rules").exists()
        assert not (fake_vsc_mcp.parent / "settings.json").exists()
        # Zero repo pollution
        assert list(project.iterdir()) == []


# ---------------------------------------------------------------------------
# 5. Host Hooks & Thin Rules Verification
# ---------------------------------------------------------------------------


def test_canonical_rules_thin_under_25_lines_and_no_briefing_or_reconcile():
    """Rules must be thin (< 25 lines) and contain 0 mentions of briefing or reconcile."""
    rules = LearnLoopIntegrator.CANONICAL_RULES
    lines = rules.strip().splitlines()
    assert len(lines) < 25, f"Rules text has {len(lines)} lines, must be < 25"
    assert "briefing" not in rules.lower(), "Rules must not mention briefing"
    assert "reconcile" not in rules.lower(), "Rules must not mention reconcile"


def test_cursor_hooks_golden_file(tmp_path: Path):
    """Cursor hooks.json matches verified golden file."""
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    fake_cursor_hooks = fake_home / ".cursor" / "hooks.json"

    with patch("pathlib.Path.home", return_value=fake_home), \
         patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"), \
         patch.object(LearnLoopIntegrator, "_get_cursor_global_hooks_path", return_value=fake_cursor_hooks):
        integrator = LearnLoopIntegrator(project_root=tmp_path, in_repo=False)
        integrator._integrate_cursor_hook(force=True)

        golden_path = FIXTURES_DIR / "cursor_hooks.json"
        expected = json.loads(golden_path.read_text(encoding="utf-8"))
        actual = json.loads(fake_cursor_hooks.read_text(encoding="utf-8"))
        assert actual == expected


def test_claude_settings_golden_file(tmp_path: Path):
    """Claude settings.json SessionStart hook matches verified golden file."""
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    fake_claude_settings = fake_home / ".claude" / "settings.json"

    with patch("pathlib.Path.home", return_value=fake_home), \
         patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"), \
         patch.object(LearnLoopIntegrator, "_get_claude_global_settings_path", return_value=fake_claude_settings):
        integrator = LearnLoopIntegrator(project_root=tmp_path, in_repo=False)
        integrator._integrate_claude_hook(force=True)

        golden_path = FIXTURES_DIR / "claude_settings.json"
        expected = json.loads(golden_path.read_text(encoding="utf-8"))
        actual = json.loads(fake_claude_settings.read_text(encoding="utf-8"))
        assert actual == expected


def test_cursor_hooks_preserves_existing_user_hooks(tmp_path: Path):
    """Integrating Cursor hook preserves existing user hooks."""
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    fake_cursor_hooks = fake_home / ".cursor" / "hooks.json"
    fake_cursor_hooks.parent.mkdir(parents=True)
    existing = {
        "version": 1,
        "hooks": {
            "sessionStart": [{"command": "echo 'custom start'"}],
            "beforeFileSave": [{"command": "ruff format"}],
        },
    }
    fake_cursor_hooks.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    with patch("pathlib.Path.home", return_value=fake_home), \
         patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"), \
         patch.object(LearnLoopIntegrator, "_get_cursor_global_hooks_path", return_value=fake_cursor_hooks):
        integrator = LearnLoopIntegrator(project_root=tmp_path, in_repo=False)
        integrator._integrate_cursor_hook(force=False)

        actual = json.loads(fake_cursor_hooks.read_text(encoding="utf-8"))
        assert actual["version"] == 1
        assert {"command": "echo 'custom start'"} in actual["hooks"]["sessionStart"]
        assert {"command": "learnloop briefing --brief --json"} in actual["hooks"]["sessionStart"]
        assert actual["hooks"]["beforeFileSave"] == [{"command": "ruff format"}]


def test_claude_settings_preserves_existing_user_settings(tmp_path: Path):
    """Integrating Claude hook preserves existing user settings."""
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    fake_claude_settings = fake_home / ".claude" / "settings.json"
    fake_claude_settings.parent.mkdir(parents=True)
    existing = {
        "theme": "dark",
        "hooks": {
            "SessionStart": [
                {
                    "matcher": "resume",
                    "hooks": [{"type": "command", "command": "echo 'custom resume'"}],
                }
            ]
        },
    }
    fake_claude_settings.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    with patch("pathlib.Path.home", return_value=fake_home), \
         patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"), \
         patch.object(LearnLoopIntegrator, "_get_claude_global_settings_path", return_value=fake_claude_settings):
        integrator = LearnLoopIntegrator(project_root=tmp_path, in_repo=False)
        integrator._integrate_claude_hook(force=False)

        actual = json.loads(fake_claude_settings.read_text(encoding="utf-8"))
        assert actual["theme"] == "dark"
        session_starts = actual["hooks"]["SessionStart"]
        assert len(session_starts) == 2
        assert any(e.get("matcher") == "startup|resume" for e in session_starts)


def test_vscode_never_gets_cursor_or_claude_hooks(tmp_path: Path):
    """VS Code integration never writes .cursor or .claude hooks."""
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    fake_vsc_mcp = fake_home / ".config" / "Code" / "User" / "mcp.json"

    with patch("pathlib.Path.home", return_value=fake_home), \
         patch.object(LearnLoopIntegrator, "_get_vscode_user_mcp_paths", return_value=[fake_vsc_mcp]):
        integrator = LearnLoopIntegrator(project_root=tmp_path, in_repo=False)
        integrator.integrate_ide("vscode")

        assert not (fake_home / ".cursor").exists()
        assert not (fake_home / ".claude").exists()
        assert not (tmp_path / ".cursor").exists()
        assert not (tmp_path / ".claude").exists()


def test_briefing_json_mode_outputs_additional_context(tmp_path: Path, capsys):
    """cmd_briefing with --brief --json outputs JSON payload with additional_context for Cursor hook."""
    from learnloop.cli import cmd_briefing
    from learnloop.config import Settings
    from learnloop.persistence.db import connect
    from learnloop.services.capture_service import start_project

    home_dir = tmp_path / "home"
    home_dir.mkdir()
    repo_dir = tmp_path / "myrepo"
    repo_dir.mkdir()

    with patch.dict(os.environ, {"LEARNLOOP_DATA_DIR": str(home_dir / ".learnloop")}):
        s = Settings.load()
        conn = connect(s.db_path)
        start_project(conn, "myrepo", str(repo_dir.resolve()))
        conn.close()

        code = cmd_briefing(repo=repo_dir, brief=True, json_mode=True)
        assert code == 0
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert "additional_context" in data
        assert "[LearnLoop] Project: myrepo" in data["additional_context"]


def test_briefing_json_mode_unregistered_exits_zero_silent(tmp_path: Path, capsys):
    """cmd_briefing in brief/json mode on unregistered repo exits 0 with no stdout."""
    from learnloop.cli import cmd_briefing

    home_dir = tmp_path / "home"
    home_dir.mkdir()
    repo_dir = tmp_path / "unregistered"
    repo_dir.mkdir()

    with patch.dict(os.environ, {"LEARNLOOP_DATA_DIR": str(home_dir / ".learnloop")}):
        code = cmd_briefing(repo=repo_dir, brief=True, json_mode=True)
        assert code == 0
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "No project registered" not in captured.err
        assert "learnloop briefing failed" not in captured.err
