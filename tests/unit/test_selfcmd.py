"""LearnLoop must be able to re-invoke itself from a PyInstaller binary, not just from source.

In a frozen build `sys.executable` is the binary, so `exe -m learnloop ...` is invalid. A real build
showed `doctor` failing its stdio probe and exiting 1 (which also fails the release build step), and
the commit hook's background queue worker and the daemon launcher had the same flaw.
"""

import re
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from learnloop import selfcmd

SRC = Path(__file__).resolve().parents[2] / "src" / "learnloop"
EXE = r"C:\Users\x\.learnloop\bin\learnloop.exe"


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)


@pytest.fixture
def from_source(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", "/usr/bin/python3")


def test_self_command_from_source_uses_dash_m(from_source):
    assert selfcmd.self_command() == ["/usr/bin/python3", "-m", "learnloop"]


def test_self_command_frozen_is_the_binary_itself(frozen):
    assert selfcmd.self_command() == [EXE]


def test_http_server_command_both_modes(from_source, monkeypatch):
    assert selfcmd.http_server_command("127.0.0.1", 8765) == [
        "/usr/bin/python3", "-m", "learnloop.http_server", "--host", "127.0.0.1", "--port", "8765",
    ]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    assert selfcmd.http_server_command("127.0.0.1", 8765) == [EXE, "http", "--host", "127.0.0.1", "--port", "8765"]


def test_doctor_stdio_probe_spawns_a_valid_command_when_frozen(frozen):
    from learnloop import daemon

    captured = {}

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        raise OSError("stop here")

    with patch.object(daemon.subprocess, "Popen", side_effect=fake_popen):
        daemon.probe_stdio_mcp()
    assert captured["cmd"] == [EXE, "serve"]


def test_commit_hook_queue_worker_spawns_a_valid_command_when_frozen(frozen, tmp_path: Path):
    from learnloop import cli

    captured = {}
    with patch.object(cli.subprocess, "Popen", side_effect=lambda cmd, **kw: captured.setdefault("cmd", cmd)):
        cli.spawn_queue_processor(tmp_path)
    assert captured["cmd"][:2] == [EXE, "process-queue"]
    assert "-m" not in captured["cmd"]


def test_no_module_hand_builds_a_dash_m_learnloop_command():
    """Everything that re-invokes LearnLoop must go through selfcmd."""
    pattern = re.compile(r'"-m"\s*,\s*"learnloop')
    offenders = [
        str(p.relative_to(SRC))
        for p in SRC.rglob("*.py")
        if "dashboard" not in p.parts and p.name != "selfcmd.py" and pattern.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == [], f"use learnloop.selfcmd instead of hand-building -m learnloop in: {offenders}"


def test_background_spawns_use_hidden_console_not_detached_process():
    """DETACHED_PROCESS makes every child `git` call open a visible console window on Windows."""
    import re
    from pathlib import Path

    from learnloop import selfcmd

    src = Path(selfcmd.__file__).parent
    for py in src.rglob("*.py"):
        assert "DETACHED_PROCESS" not in py.read_text(encoding="utf-8"), py
    if sys.platform == "win32":
        assert selfcmd.no_window_flags() == selfcmd.CREATE_NO_WINDOW
        assert selfcmd.no_window_flags(new_group=True) & selfcmd.CREATE_NEW_PROCESS_GROUP
    else:
        assert selfcmd.no_window_flags() == 0


def test_detached_children_of_a_frozen_build_are_independent_instances():
    with patch.object(selfcmd, "is_frozen", return_value=True):
        env = selfcmd.detached_env()
    assert env is not None and env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    with patch.object(selfcmd, "is_frozen", return_value=False):
        assert selfcmd.detached_env() is None
