#!/usr/bin/env python3
"""
LearnLoop Standalone Binary Builder.
Builds a single, zero-dependency executable for Windows, macOS, or Linux using PyInstaller.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def run_isolated_doctor(binary: Path) -> subprocess.CompletedProcess:
    """Run `<binary> doctor` against a throwaway home so the self-check is hermetic.

    Running it against the developer's real home reads (and can create folders in) their real
    ~/.learnloop, and fails on any machine that has an editor installed but no LearnLoop entry.
    IDE-detection variables are removed so `doctor` does not look for an editor config.
    """
    import tempfile

    ide_signals = (
        "CURSOR_TRACE_ID", "CURSOR_VERSION", "WINDSURF_VERSION", "ANTIGRAVITY_AGENT",
        "ANTIGRAVITY_VSCODE_HOST", "ZED_TERM", "CLAUDE_CODE", "CLAUDE_PROJECT_DIR",
        "TERM_PROGRAM", "TERM_PROGRAM_VERSION", "LEARNLOOP_DB", "LEARNLOOP_DATA_DIR",
    )
    with tempfile.TemporaryDirectory(prefix="learnloop-build-check-") as tmp:
        home = Path(tmp) / "home"
        work = Path(tmp) / "work"
        home.mkdir()
        work.mkdir()
        env = {
            k: v for k, v in os.environ.items()
            if k not in ide_signals and not k.startswith("VSCODE_")
        }
        env.update(
            HOME=str(home),
            USERPROFILE=str(home),
            APPDATA=str(home / "AppData" / "Roaming"),
            LOCALAPPDATA=str(home / "AppData" / "Local"),
            XDG_CONFIG_HOME=str(home / ".config"),
            XDG_DATA_HOME=str(home / ".local" / "share"),
        )
        return subprocess.run(
            [str(binary), "doctor"], capture_output=True, text=True, env=env, cwd=str(work), timeout=180
        )


def main() -> int:
    root_dir = Path(__file__).resolve().parent.parent
    src_dir = root_dir / "src"
    entry_point = src_dir / "learnloop" / "cli.py"

    if not entry_point.exists():
        sys.stderr.write(f"Error: Entry point {entry_point} not found.\n")
        return 1

    print(f"=== Building Standalone LearnLoop Binary ===")
    print(f"Repository Root: {root_dir}")
    print(f"Entry Point:     {entry_point}")

    sep = os.pathsep

    # Static data files to package inside the single binary
    datas = [
        f"{src_dir / 'learnloop' / 'dashboard' / 'static'}{sep}learnloop/dashboard/static",
        f"{src_dir / 'learnloop' / 'persistence' / 'migrations'}{sep}learnloop/persistence/migrations",
        f"{src_dir / 'learnloop' / 'taxonomy' / 'skills.yaml'}{sep}learnloop/taxonomy",
    ]

    hidden_imports = [
        "aiosqlite",
        "mcp",
        "mcp.server",
        "mcp.server.fastmcp",
        "platformdirs",
        "yaml",
        "sqlite3",
        "fastapi",
        "uvicorn",
        "starlette",
        "sse_starlette",
        "python_multipart",
        "webview",
        "learnloop",
        "learnloop.cli",
        "learnloop.config",
        "learnloop.logging",
        "learnloop.server",
        "learnloop.gui",
        "learnloop.integrator",
        "learnloop.dashboard.server",
        "learnloop.http_server",
        "learnloop.persistence.db",
        "learnloop.persistence.async_db",
        "learnloop.persistence.db_resilience",
        "learnloop.persistence.migrations.migration_014_mcp_native_helpers",
        "learnloop.taxonomy.loader",
        "learnloop.mcp.tools.cluster",
    ]

    excludes = [
        "tkinter",
        "matplotlib",
        "numpy",
        "pandas",
        "torch",
        "scipy",
        "PIL",
    ]

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name",
        "learnloop",
        "--onefile",
        "--clean",
        "--paths",
        str(src_dir),
    ]

    for d in datas:
        cmd.extend(["--add-data", d])

    for hi in hidden_imports:
        cmd.extend(["--hidden-import", hi])

    for ex in excludes:
        cmd.extend(["--exclude-module", ex])

    try:
        import webview  # noqa: F401

        cmd.extend(["--collect-all", "webview"])
    except ImportError:
        pass

    cmd.append(str(entry_point))

    print("\nRunning PyInstaller command:")
    print(" ".join(cmd[:8]), "... [truncated]")

    ret = subprocess.run(cmd, cwd=str(root_dir))
    if ret.returncode != 0:
        sys.stderr.write("Build failed!\n")
        return ret.returncode

    exe_name = "learnloop.exe" if sys.platform == "win32" else "learnloop"
    built_path = root_dir / "dist" / exe_name

    if built_path.exists():
        size_mb = built_path.stat().st_size / (1024 * 1024)
        print(f"\n[SUCCESS] Standalone binary built successfully!")
        print(f"Path: {built_path}")
        print(f"Size: {size_mb:.2f} MB")

        print("\nVerifying built binary execution (isolated home, no IDE signals):")
        test_run = run_isolated_doctor(built_path)
        print(f"Exit code: {test_run.returncode}")
        if test_run.stderr:
            print(f"Stderr: {test_run.stderr.strip()}")
        if test_run.stdout:
            print(f"Stdout: {test_run.stdout.strip()}")
        if test_run.returncode != 0:
            sys.stderr.write(f"\n[ERROR] Verification self-check failed with exit code {test_run.returncode}!\n")
            return test_run.returncode
        print("\n[OK] Built binary verification self-check passed successfully.")
        return 0
    else:
        sys.stderr.write(f"Expected binary {built_path} not found.\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
