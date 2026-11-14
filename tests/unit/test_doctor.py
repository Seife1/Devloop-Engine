"""Unit tests for cmd_doctor diagnostic command."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from learnloop.cli import HOOK_MARKER, cmd_doctor
from learnloop.persistence.db import connect


@pytest.fixture
def clean_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Fixture providing isolated HOME and LEARNLOOP_DATA_DIR."""
    home_dir = tmp_path / "home"
    home_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("USERPROFILE", str(home_dir))
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("LEARNLOOP_DATA_DIR", str(home_dir / ".learnloop"))
    monkeypatch.delenv("LEARNLOOP_DB", raising=False)
    # Clear IDE environment variables
    for k in ("CURSOR_TRACE_ID", "CURSOR_VERSION", "WINDSURF_VERSION", "ANTIGRAVITY_AGENT", "VSCODE_PID", "ZED_TERM", "CLAUDE_CODE", "TERM_PROGRAM"):
        monkeypatch.delenv(k, raising=False)
    return home_dir


def test_cmd_doctor_healthy_clean_environment(clean_home: Path, tmp_path: Path) -> None:
    """With daemon down, no IDE detected, and no project registered, doctor returns 0 and does not raise."""
    work_dir = tmp_path / "scratch"
    work_dir.mkdir(parents=True, exist_ok=True)

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
        code = cmd_doctor(repo=work_dir)
        assert code == 0


def test_cmd_doctor_with_valid_post_commit_hook(clean_home: Path, tmp_path: Path) -> None:
    """Git repo with verified post-commit hook pointing to existing interpreter returns 0."""
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    hooks_dir = repo / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)

    hook_file = hooks_dir / "post-commit"
    hook_content = f'#!/bin/sh\n# {HOOK_MARKER}\n"{sys.executable}" -m learnloop record-commit\n'
    hook_file.write_text(hook_content, encoding="utf-8")

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
        code = cmd_doctor(repo=repo)
        assert code == 0


def test_cmd_doctor_fails_when_hook_executable_missing(clean_home: Path, tmp_path: Path) -> None:
    """Git repo with post-commit hook pointing to non-existent executable returns 1."""
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    hooks_dir = repo / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)

    hook_file = hooks_dir / "post-commit"
    missing_bin = tmp_path / "nonexistent" / "python_missing.exe"
    hook_content = f'#!/bin/sh\n# {HOOK_MARKER}\n"{missing_bin}" -m learnloop record-commit\n'
    hook_file.write_text(hook_content, encoding="utf-8")

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
        code = cmd_doctor(repo=repo)
        assert code == 1


def test_cmd_doctor_fails_when_registered_repo_missing_hook(clean_home: Path, tmp_path: Path) -> None:
    """If repo is registered in SQLite but hook file is missing, doctor returns 1."""
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)

    db_path = clean_home / ".learnloop" / "learnloop.db"
    conn = connect(db_path)
    conn.execute(
        "INSERT INTO projects (id, name, repo_path, created_at) VALUES ('p1', 'repo', ?, '2026-11-08T00:00:00Z')",
        (str(repo.resolve()),),
    )
    conn.commit()
    conn.close()

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
        code = cmd_doctor(repo=repo)
        assert code == 1


def test_cmd_doctor_with_valid_vscode_config(clean_home: Path, tmp_path: Path) -> None:
    """Valid in-repo VS Code config with servers key returns 0."""
    repo = tmp_path / "repo"
    vscode_dir = repo / ".vscode"
    vscode_dir.mkdir(parents=True, exist_ok=True)

    mcp_file = vscode_dir / "mcp.json"
    mcp_file.write_text(
        json.dumps({
            "servers": {
                "learnloop": {
                    "type": "stdio",
                    "command": sys.executable,
                    "args": ["serve"],
                }
            }
        }),
        encoding="utf-8",
    )

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
        code = cmd_doctor(repo=repo, ide="vscode")
        assert code == 0


def test_cmd_doctor_with_valid_cursor_config(clean_home: Path, tmp_path: Path) -> None:
    """Valid in-repo Cursor config with mcpServers key returns 0."""
    repo = tmp_path / "repo"
    cursor_dir = repo / ".cursor"
    cursor_dir.mkdir(parents=True, exist_ok=True)

    mcp_file = cursor_dir / "mcp.json"
    mcp_file.write_text(
        json.dumps({
            "mcpServers": {
                "learnloop": {
                    "command": sys.executable,
                    "args": ["serve"],
                }
            }
        }),
        encoding="utf-8",
    )

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
        code = cmd_doctor(repo=repo, ide="cursor")
        assert code == 0


def test_cmd_doctor_with_valid_zed_config(clean_home: Path, tmp_path: Path) -> None:
    """Valid in-repo Zed config with context_servers nested command returns 0."""
    repo = tmp_path / "repo"
    zed_dir = repo / ".zed"
    zed_dir.mkdir(parents=True, exist_ok=True)

    settings_file = zed_dir / "settings.json"
    settings_file.write_text(
        json.dumps({
            "context_servers": {
                "learnloop": {
                    "command": {
                        "path": sys.executable,
                        "args": ["serve"],
                    }
                }
            }
        }),
        encoding="utf-8",
    )

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
        code = cmd_doctor(repo=repo, ide="zed")
        assert code == 0


def test_cmd_doctor_rejects_hybrid_url_config(clean_home: Path, tmp_path: Path) -> None:
    """Config mixing command and url returns 1."""
    repo = tmp_path / "repo"
    cursor_dir = repo / ".cursor"
    cursor_dir.mkdir(parents=True, exist_ok=True)

    mcp_file = cursor_dir / "mcp.json"
    mcp_file.write_text(
        json.dumps({
            "mcpServers": {
                "learnloop": {
                    "command": sys.executable,
                    "args": ["serve"],
                    "url": "http://127.0.0.1:8765/mcp",
                }
            }
        }),
        encoding="utf-8",
    )

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
        code = cmd_doctor(repo=repo, ide="cursor")
        assert code == 1


def test_cmd_doctor_accepts_bare_learnloop_with_empty_args(clean_home: Path, tmp_path: Path) -> None:
    """Bare 'learnloop' binary with args: [] is accepted because it defaults to serve over stdio."""
    repo = tmp_path / "repo"
    vscode_dir = repo / ".vscode"
    vscode_dir.mkdir(parents=True, exist_ok=True)

    mcp_file = vscode_dir / "mcp.json"
    mcp_file.write_text(
        json.dumps({
            "mcpServers": {
                "learnloop": {
                    "command": "learnloop",
                    "args": [],
                }
            }
        }),
        encoding="utf-8",
    )

    with patch("shutil.which", return_value="C:/fake/path/learnloop.exe"):
        with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
            code = cmd_doctor(repo=repo, ide="vscode")
            assert code == 0


def test_cmd_doctor_fails_when_stdio_probe_fails(clean_home: Path, tmp_path: Path) -> None:
    """If stdio MCP server fails to respond, doctor returns 1."""
    work_dir = tmp_path / "scratch"
    work_dir.mkdir(parents=True, exist_ok=True)

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": False, "error": "Connection timed out"}):
        code = cmd_doctor(repo=work_dir)
        assert code == 1


def test_cmd_doctor_never_raises_on_corrupt_database(clean_home: Path, tmp_path: Path) -> None:
    """If SQLite database file is corrupted, doctor prints diagnostic error and returns 1 without raising."""
    db_path = clean_home / ".learnloop" / "learnloop.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.write_bytes(b"CORRUPTED INVALID SQLITE FILE HEADER")

    with patch("learnloop.daemon.probe_stdio_mcp", return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]}):
        code = cmd_doctor(repo=tmp_path)
        assert code == 1
