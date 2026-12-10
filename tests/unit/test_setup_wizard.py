"""Item 5: the /setup wizard exists and is repo-safe; remote connector scripts never pollute repos."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from learnloop.http_server import create_app
from learnloop.integrator import LearnLoopIntegrator


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    (home / "AppData" / "Roaming" / "Code" / "User").mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LEARNLOOP_DATA_DIR", str(tmp_path / "data"))
    with patch("pathlib.Path.home", return_value=home), \
         patch.object(LearnLoopIntegrator, "_resolve_command", return_value="learnloop"), \
         patch.object(LearnLoopIntegrator, "_resolve_codegraph_command", return_value=None):
        with TestClient(create_app()) as c:
            c.home = home  # type: ignore[attr-defined]
            yield c


def test_setup_page_is_a_real_wizard(client):
    r = client.get("/setup")
    assert r.status_code == 200
    assert "Connect selected tools" in r.text
    assert "learnloop init" in r.text


def test_setup_status_lists_user_level_ides_only(client):
    ids = {i["id"] for i in client.get("/api/setup/status").json()["ides"]}
    assert ids == {"vscode", "cursor", "claude", "windsurf", "zed"}
    assert "agents" not in ids  # would write AGENTS.md into a project root


def test_api_setup_installs_rules_without_touching_any_repo(client):
    r = client.post("/api/setup", json={"ides": ["vscode"]})
    assert r.status_code == 200
    assert r.json()["results"][0]["ok"] is True
    assert (client.home / ".copilot" / "instructions" / "learnloop.instructions.md").exists()


def test_api_setup_rejects_empty_and_unknown(client):
    assert client.post("/api/setup", json={"ides": []}).status_code == 400
    assert client.post("/api/setup", json={"ides": ["agents", "bogus"]}).status_code == 400


def test_api_setup_refuses_non_loopback_clients(client):
    with TestClient(create_app(), client=("203.0.113.9", 5000)) as remote:
        assert remote.post("/api/setup", json={"ides": ["vscode"]}).status_code == 403
        assert remote.get("/api/setup/status").status_code == 403


@pytest.mark.parametrize("route", ["/setup.sh", "/setup.ps1"])
def test_remote_scripts_do_not_write_rules_or_workspace_configs(client, route):
    text = client.get(route).text
    assert "http://testserver" in text
    for forbidden in ("AGENTS.md", ".windsurfrules", ".vscode", ".cursor\\mcp.json\"\n", "Set-Content -Path \".git"):
        assert forbidden not in text, forbidden
    assert "learnloop-hook" in text


def _bash() -> str | None:
    """Git Bash on Windows (plain `bash` there may be the WSL launcher), else PATH bash."""
    git = shutil.which("git")
    if git and sys.platform == "win32":
        for rel in ("../../bin/bash.exe", "../bin/bash.exe"):
            cand = (Path(git).parent / rel).resolve()
            if cand.exists():
                return str(cand)
        return None
    return shutil.which("bash")


@pytest.mark.skipif(not _bash() or not shutil.which("git"), reason="needs bash and git")
def test_remote_sh_keeps_existing_hook_and_is_idempotent(client, tmp_path):
    script = tmp_path / "setup.sh"
    script.write_text(client.get("/setup.sh").text, encoding="utf-8", newline="\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    hook = repo / ".git" / "hooks" / "post-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho user-hook\n", encoding="utf-8", newline="\n")
    home = tmp_path / "home2"
    (home / ".cursor").mkdir(parents=True)
    (home / ".cursor" / "mcp.json").write_text(json.dumps({"mcpServers": {"other": {"url": "x"}}}))

    env = {
        "HOME": str(home),
        "USERPROFILE": str(home),  # Windows Python resolves ~ from this, not HOME
        "APPDATA": str(home / "AppData" / "Roaming"),
        "PATH": __import__("os").environ["PATH"],
    }
    for _ in range(2):
        proc = subprocess.run([_bash(), str(script)], cwd=repo, env=env, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr

    content = hook.read_text(encoding="utf-8")
    assert "echo user-hook" in content
    assert content.count("learnloop-hook: non-blocking") == 1
    servers = json.loads((home / ".cursor" / "mcp.json").read_text())["mcpServers"]
    assert "other" in servers and "learnloop" in servers
    assert sorted(p.name for p in repo.iterdir()) == [".git"]  # nothing written into the repo
