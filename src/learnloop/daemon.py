"""LearnLoop Daemon Lifecycle, Topology Detection & Reachability Prober.

Provides automatic background daemon management, cross-environment topology
detection (Native, WSL2, DevContainers, Remote SSH), and live MCP protocol
health probes.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_PORT = 8765
DEFAULT_HOST = "127.0.0.1"


def _no_window() -> int:
    from learnloop.selfcmd import no_window_flags

    return no_window_flags()


def get_learnloop_home() -> Path:
    """Return user's ~/.learnloop directory."""
    p = Path.home() / ".learnloop"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_pid_path() -> Path:
    """Return path to the active daemon PID file."""
    return get_learnloop_home() / "daemon.pid"


def get_daemon_log_path() -> Path:
    """Return path to the daemon output log file."""
    log_dir = get_learnloop_home() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "daemon.log"


def detect_topology() -> dict[str, Any]:
    """Detect the host-guest execution environment and network topology."""
    sys_name = platform.system()
    is_wsl = False
    is_container = False
    is_ssh = bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_CLIENT") or os.environ.get("SSH_TTY"))

    if sys_name == "Linux":
        # Check WSL
        try:
            if Path("/proc/version").exists():
                proc_ver = Path("/proc/version").read_text(encoding="utf-8").lower()
                if "microsoft" in proc_ver or "wsl" in proc_ver:
                    is_wsl = True
        except Exception:
            pass

        if "WSL_DISTRO_NAME" in os.environ or "WSL_INTEROP" in os.environ:
            is_wsl = True

        # Check Docker / DevContainer
        if Path("/.dockerenv").exists() or os.environ.get("DEVCONTAINER") == "true" or "REMOTE_CONTAINERS" in os.environ:
            is_container = True

    env_type = "native"
    if is_wsl:
        env_type = "wsl"
    elif is_container:
        env_type = "devcontainer"
    elif is_ssh:
        env_type = "ssh"

    forward_cmd = None
    if is_ssh:
        forward_cmd = f"ssh -L {DEFAULT_PORT}:localhost:{DEFAULT_PORT} <user>@<remote-host>"
    elif is_container:
        forward_cmd = f"Forward container port {DEFAULT_PORT} -> host {DEFAULT_PORT}"

    return {
        "platform": sys_name,
        "environment": env_type,
        "is_wsl": is_wsl,
        "is_container": is_container,
        "is_ssh": is_ssh,
        "is_native": (env_type == "native"),
        "bind_host": DEFAULT_HOST,
        "port": DEFAULT_PORT,
        "local_url": f"http://127.0.0.1:{DEFAULT_PORT}",
        "mcp_url": f"http://127.0.0.1:{DEFAULT_PORT}/mcp",
        "forward_cmd": forward_cmd,
    }


def is_pid_alive(pid: int) -> bool:
    """Check whether a process with the given PID is running."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            SYNCHRONIZE = 0x00100000
            process = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
            if process != 0:
                kernel32.CloseHandle(process)
                return True
            return False
        except Exception:
            return False
    else:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


def is_daemon_running(port: int = DEFAULT_PORT, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    """Probe the health endpoint to see if the HTTP/SSE daemon is responding."""
    url = f"http://{host}:{port}/health"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "LearnLoop-Doctor/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def get_current_pid() -> int | None:
    """Read PID from ~/.learnloop/daemon.pid if valid and alive."""
    pid_file = get_pid_path()
    if not pid_file.exists():
        return None
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        if is_pid_alive(pid):
            return pid
    except Exception:
        pass
    return None


def stop_daemon() -> bool:
    """Stop the running LearnLoop background daemon process if active."""
    pid = get_current_pid()
    pid_file = get_pid_path()
    stopped = False

    if pid and is_pid_alive(pid):
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    creationflags=_no_window(),
                )
            else:
                import signal
                os.kill(pid, signal.SIGTERM)
                time.sleep(0.2)
                if is_pid_alive(pid):
                    os.kill(pid, signal.SIGKILL)
            stopped = True
        except Exception:
            pass

    if pid_file.exists():
        try:
            pid_file.unlink()
        except Exception:
            pass

    return stopped


def ensure_daemon(
    port: int = DEFAULT_PORT,
    host: str = DEFAULT_HOST,
    wait_timeout: float = 3.5,
) -> dict[str, Any]:
    """Ensure the LearnLoop streamable HTTP/SSE daemon is running, spawning it if needed."""
    if is_daemon_running(port=port):
        return {
            "status": "running",
            "already_running": True,
            "port": port,
            "pid": get_current_pid(),
            "url": f"http://127.0.0.1:{port}",
        }

    # Prepare command to launch daemon in background
    from learnloop.selfcmd import http_server_command, no_window_flags

    cmd = http_server_command(host, port)

    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }

    if sys.platform == "win32":
        kwargs["creationflags"] = no_window_flags(new_group=True)
    else:
        kwargs["start_new_session"] = True

    from learnloop.selfcmd import detached_env

    env = detached_env()
    if env is not None:
        kwargs["env"] = env

    proc = None
    try:
        proc = subprocess.Popen(cmd, **kwargs)
        pid = proc.pid
        get_pid_path().write_text(str(pid), encoding="utf-8")
    except PermissionError:
        # Fallback if running inside a restricted job object
        try:
            kwargs.pop("creationflags", None)
            proc = subprocess.Popen(cmd, **kwargs)
            pid = proc.pid
            get_pid_path().write_text(str(pid), encoding="utf-8")
        except Exception as exc:
            return {
                "status": "error",
                "already_running": False,
                "error": f"Failed to spawn daemon: {exc}",
                "port": port,
                "pid": None,
            }
    except Exception as exc:
        return {
            "status": "error",
            "already_running": False,
            "error": f"Failed to spawn daemon: {exc}",
            "port": port,
            "pid": None,
        }

    # Wait for daemon to become ready
    deadline = time.time() + wait_timeout
    ready = False
    while time.time() < deadline:
        if is_daemon_running(port=port):
            ready = True
            break
        time.sleep(0.15)

    log_file = get_daemon_log_path()
    return {
        "status": "started" if ready else "timeout",
        "already_running": False,
        "port": port,
        "pid": pid,
        "ready": ready,
        "url": f"http://127.0.0.1:{port}",
        "log_path": str(log_file),
    }


def probe_endpoint(base_url: str = f"http://127.0.0.1:{DEFAULT_PORT}", timeout: float = 1.5) -> dict[str, Any]:
    """Perform a live probe against the LearnLoop daemon and a real MCP protocol handshake."""
    base = base_url.rstrip("/")
    health_url = f"{base}/health"
    mcp_url = f"{base}/mcp"

    t0 = time.perf_counter()
    daemon_up = False
    mcp_ready = False
    latency_ms = None
    tools: list[str] = []
    error = None
    db_healthy = False

    # 1. Probe /health for daemon up and db health
    try:
        req = urllib.request.Request(health_url, headers={"User-Agent": "LearnLoop-Doctor/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                daemon_up = True
                data = json.loads(resp.read().decode("utf-8"))
                latency_ms = round((time.perf_counter() - t0) * 1000, 1)

                db_val = data.get("database")
                if isinstance(db_val, dict):
                    db_healthy = db_val.get("status") == "healthy"
                elif db_val:
                    try:
                        db_healthy = Path(str(db_val)).exists()
                    except Exception:
                        db_healthy = True

                tools = data.get("tools", [])
    except Exception as exc:
        error = f"/health probe failed: {exc}"

    # 2. Probe /mcp with real MCP initialize handshake
    if daemon_up:
        try:
            init_payload = json.dumps({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "learnloop-doctor-probe", "version": "1.0"},
                },
            }).encode("utf-8")
            mcp_req = urllib.request.Request(
                mcp_url,
                data=init_payload,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                    "User-Agent": "LearnLoop-Doctor/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(mcp_req, timeout=timeout) as mcp_resp:
                if mcp_resp.status == 200:
                    resp_text = mcp_resp.read().decode("utf-8")
                    if "learnloop" in resp_text:
                        mcp_ready = True
                        if not tools:
                            tools = ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]
                else:
                    error = f"MCP initialize returned status {mcp_resp.status}"
        except Exception as mcp_exc:
            error = f"MCP handshake failed: {mcp_exc}"

    return {
        "reachable": daemon_up,
        "daemon_up": daemon_up,
        "mcp_ready": mcp_ready,
        "latency_ms": latency_ms,
        "status": "healthy" if mcp_ready else ("daemon_up" if daemon_up else "unreachable"),
        "db_healthy": db_healthy,
        "tools": tools,
        "error": error,
    }


def probe_stdio_mcp(timeout: float = 5.0) -> dict[str, Any]:
    """Spawn learnloop serve over stdio, perform JSON-RPC initialize and tools/list."""
    from learnloop.selfcmd import self_command

    cmd = [*self_command(), "serve"]
    proc = None
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            creationflags=_no_window(),
        )

        init_req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "doctor", "version": "1.0"},
            },
        }
        proc.stdin.write(json.dumps(init_req) + "\n")
        proc.stdin.flush()

        line1 = proc.stdout.readline()
        if not line1:
            return {"ready": False, "error": "No response from stdio server on initialize"}
        resp1 = json.loads(line1)
        if "error" in resp1:
            return {"ready": False, "error": f"Initialize error: {resp1['error']}"}

        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()

        list_req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        proc.stdin.write(json.dumps(list_req) + "\n")
        proc.stdin.flush()

        line2 = proc.stdout.readline()
        if not line2:
            return {"ready": False, "error": "No response from stdio server on tools/list"}
        resp2 = json.loads(line2)
        tools = resp2.get("result", {}).get("tools", [])
        tool_names = [t.get("name") for t in tools]
        server_info = resp1.get("result", {}).get("serverInfo", {})

        return {
            "ready": True,
            "server_info": server_info,
            "tools": tool_names,
        }
    except Exception as exc:
        return {"ready": False, "error": str(exc)}
    finally:
        if proc:
            try:
                proc.stdin.close()
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
