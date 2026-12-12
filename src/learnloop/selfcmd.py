"""How LearnLoop re-invokes itself as a child process.

From source, `sys.executable` is the Python interpreter and LearnLoop runs as `python -m learnloop`.
In a PyInstaller build, `sys.executable` is the standalone binary itself, and `exe -m learnloop ...`
is not a valid command line. Every place that spawns a LearnLoop child (the commit hook's queue
worker, the background daemon, the doctor's MCP probe) must go through here.
"""

from __future__ import annotations

import os
import sys


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def self_command() -> list[str]:
    """argv prefix that runs the `learnloop` CLI (append a subcommand and its arguments)."""
    if is_frozen():
        return [sys.executable]
    return [sys.executable, "-m", "learnloop"]


def http_server_command(host: str, port: int) -> list[str]:
    """argv that runs the HTTP server / dashboard daemon in the foreground."""
    if is_frozen():
        return [sys.executable, "http", "--host", host, "--port", str(port)]
    return [sys.executable, "-m", "learnloop.http_server", "--host", host, "--port", str(port)]


# Windows only: run children with a hidden console. a detached (console-less) process makes every
# console child of the detached process (e.g. each `git` call) open its own visible window.
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200


def no_window_flags(new_group: bool = False) -> int:
    """`creationflags` that keep child processes from popping up console windows (0 off Windows)."""
    if sys.platform != "win32":
        return 0
    return CREATE_NO_WINDOW | (CREATE_NEW_PROCESS_GROUP if new_group else 0)


def detached_env() -> dict[str, str] | None:
    """Environment for a child that must OUTLIVE this process (daemon, hook queue worker).

    A frozen one-file build unpacks to a temp dir that the parent deletes on exit. Since PyInstaller 6.9 a
    child started via sys.executable re-uses that dir unless told it is an independent instance, which makes
    the parent's cleanup fail ("Failed to remove temporary directory") and can break the child.
    Returns None (inherit as-is) when not frozen.
    """
    if not is_frozen():
        return None
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
