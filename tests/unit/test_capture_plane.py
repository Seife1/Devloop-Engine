"""Unit and integration tests for Phase 3 capture plane.

Verifies:
- Idempotent ingest & double-ingest
- Multi-thread and multi-process concurrent queue ingestion safety
- Persistent PermissionError quarantine after MAX_LOCK_RETRIES
- cmd_process_queue execution & BRIEFING.md generation
- Exit test: proving background process did work BEFORE briefing is run
- Fallback path: briefing alone works when background spawn is disabled
- spawn_queue_processor non-blocking execution & logging to ~/.learnloop/logs/capture.log
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from learnloop.capture.queue import MAX_LOCK_RETRIES, _LOCK_RETRIES, ingest, queue_dir, write_queue_entry
from learnloop.cli import cmd_briefing, cmd_init, cmd_process_queue, spawn_queue_processor
from learnloop.config import Settings, get_workspace_storage_dir
from learnloop.domain import clock
from learnloop.persistence.db import connect
from learnloop.services import capture_service, reconcile_service
from learnloop.services.briefing_service import format_briefing_markdown, get_session_briefing, write_briefing_markdown
from learnloop.daemon import stop_daemon


def _wait_for(predicate, timeout: float = 20.0, interval: float = 0.05) -> bool:
    """Poll instead of sleeping: the post-commit hook runs detached, so its timing varies with load."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def test_format_and_write_briefing_markdown(tmp_path: Path):
    repo = tmp_path / "test_repo"
    repo.mkdir()
    briefing_payload = {
        "readiness": {"headline": "2 of 4 parts explained (1 stale)"},
        "changes_since_briefing": {
            "new_commits": 3,
            "unexplained_commits": 1,
            "stale_items_count": 1,
        },
        "due": [{"key": "auth", "title": "Auth"}],
        "waiting": 1,
        "suggested_next": "review",
    }
    md = format_briefing_markdown(briefing_payload)
    assert "# LearnLoop Session Briefing" in md
    assert "2 of 4 parts explained (1 stale)" in md
    assert "**New commits:** 3" in md
    assert "**Unexplained commits:** 1" in md
    assert "**Due for review:** 1" in md

    # Write in ghost mode
    path = write_briefing_markdown(repo, briefing_payload)
    assert path.exists()
    assert path.name == "BRIEFING.md"
    assert path.read_text(encoding="utf-8") == md

    # Write in-repo mode
    (repo / ".learn").mkdir()
    path_in_repo = write_briefing_markdown(repo, briefing_payload)
    assert path_in_repo.exists()
    assert path_in_repo.parent == repo / ".learn"


def test_double_ingest_idempotency(tmp_path: Path):
    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    settings = Settings(db_path=db_path)
    repo = tmp_path / "repo"
    repo.mkdir()

    proj = capture_service.start_project(conn, "repo", str(repo))
    pid = proj["id"]

    # Write a queue entry
    sha = "a" * 40
    write_queue_entry(repo, sha, "feat: test commit", ["src/main.py"], clock.iso(clock.utcnow()))

    # First ingest: ingested=1
    stats1 = ingest(conn, settings, pid, repo)
    assert stats1["ingested"] == 1
    assert stats1["duplicates"] == 0
    assert stats1["rejected"] == 0

    # Write identical queue entry again (simulating duplicate webhook / write)
    write_queue_entry(repo, sha, "feat: test commit", ["src/main.py"], clock.iso(clock.utcnow()))

    # Second ingest: duplicate=1, rejected=0
    stats2 = ingest(conn, settings, pid, repo)
    assert stats2["ingested"] == 0
    assert stats2["duplicates"] == 1
    assert stats2["rejected"] == 0

    # Queue file should be unlinked, not renamed to .failed
    q_dir = queue_dir(repo)
    assert not (q_dir / f"{sha}.json").exists()
    assert not (q_dir / f"{sha}.failed").exists()
    conn.close()


def test_permission_error_quarantines_after_max_retries(tmp_path: Path):
    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    settings = Settings(db_path=db_path)
    repo = tmp_path / "repo"
    repo.mkdir()

    proj = capture_service.start_project(conn, "repo", str(repo))
    pid = proj["id"]

    sha = "b" * 40
    path = write_queue_entry(repo, sha, "feat: locked file", ["file.py"], clock.iso(clock.utcnow()))

    _LOCK_RETRIES.clear()
    with patch.object(Path, "read_text", side_effect=PermissionError("Sharing violation")):
        # First 2 attempts: should continue and increment retries
        stats1 = ingest(conn, settings, pid, repo)
        assert stats1["rejected"] == 0
        assert _LOCK_RETRIES[path.name] == 1

        stats2 = ingest(conn, settings, pid, repo)
        assert stats2["rejected"] == 0
        assert _LOCK_RETRIES[path.name] == 2

        # 3rd attempt reaches MAX_LOCK_RETRIES: should quarantine to .failed
        stats3 = ingest(conn, settings, pid, repo)
        assert stats3["rejected"] == 1

    # Verify quarantined file exists
    assert (path.parent / f"{sha}.failed").exists()
    assert not path.exists()
    conn.close()


def test_concurrent_ingest_safety_threads(tmp_path: Path):
    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    settings = Settings(db_path=db_path)
    repo = tmp_path / "repo"
    repo.mkdir()

    proj = capture_service.start_project(conn, "repo", str(repo))
    pid = proj["id"]
    conn.close()

    commit_shas = [f"{i:040x}" for i in range(1, 21)]
    for sha in commit_shas:
        write_queue_entry(
            repo, sha, f"feat: commit {sha[:6]}", ["file.py"], clock.iso(clock.utcnow())
        )

    def _worker_ingest():
        worker_conn = connect(db_path)
        try:
            return ingest(worker_conn, settings, pid, repo)
        finally:
            worker_conn.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(_worker_ingest) for _ in range(4)]
        results = [f.result() for f in futures]

    total_ingested = sum(r["ingested"] for r in results)
    total_rejected = sum(r["rejected"] for r in results)

    assert total_ingested == 20
    assert total_rejected == 0

    q_dir = queue_dir(repo)
    assert len(list(q_dir.glob("*.json"))) == 0
    assert len(list(q_dir.glob("*.failed"))) == 0

    verify_conn = connect(db_path)
    count = verify_conn.execute("SELECT COUNT(*) FROM commits WHERE project_id=?", (pid,)).fetchone()[0]
    verify_conn.close()
    assert count == 20


def test_multi_process_concurrency_safety(tmp_path: Path):
    """Test multi-process concurrency (hook spawned process + second ingest process on same DB)."""
    db_path = tmp_path / "shared.db"
    repo = tmp_path / "repo"
    repo.mkdir()

    # Init SQLite DB and project
    conn = connect(db_path)
    proj = capture_service.start_project(conn, "repo", str(repo.resolve()))
    pid = proj["id"]
    conn.close()

    # Write 10 queue entries
    commit_shas = [f"{i:040d}" for i in range(1, 11)]
    for sha in commit_shas:
        write_queue_entry(
            repo, sha, f"feat: multi-proc commit {sha[:6]}", ["main.py"], clock.iso(clock.utcnow())
        )

    env = os.environ.copy()
    env["LEARNLOOP_DB"] = str(db_path)

    # Spawn 2 separate OS processes running process-queue concurrently
    proc1 = subprocess.Popen(
        [sys.executable, "-m", "learnloop", "process-queue", "--repo", str(repo)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    proc2 = subprocess.Popen(
        [sys.executable, "-m", "learnloop", "process-queue", "--repo", str(repo)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    out1, err1 = proc1.communicate(timeout=10)
    out2, err2 = proc2.communicate(timeout=10)

    # Neither process should fail or report lock errors
    assert proc1.returncode == 0, f"proc1 failed: {err1}"
    assert proc2.returncode == 0, f"proc2 failed: {err2}"
    assert "locked" not in err1.lower()
    assert "locked" not in err2.lower()

    # All 10 commits should be ingested into the DB
    verify_conn = connect(db_path)
    count = verify_conn.execute("SELECT COUNT(*) FROM commits WHERE project_id=?", (pid,)).fetchone()[0]
    verify_conn.close()
    assert count == 10

    # All queue files unlinked
    q_dir = queue_dir(repo)
    assert len(list(q_dir.glob("*.json"))) == 0
    assert len(list(q_dir.glob("*.failed"))) == 0


def test_cmd_process_queue_and_briefing(tmp_path: Path):
    db_path = tmp_path / "test.db"
    repo = tmp_path / "repo"
    repo.mkdir()

    # Initialize git repo
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Developer"], cwd=repo, check=True)

    test_file = repo / "main.py"
    test_file.write_text("print('hello')")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "feat: initial commit"], cwd=repo, check=True)

    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    # Write queue entry
    write_queue_entry(repo, sha, "feat: initial commit", ["main.py"], clock.iso(clock.utcnow()))

    with patch("learnloop.config.Settings.load") as mock_settings:
        mock_settings.return_value = Settings(db_path=db_path)

        # Run process-queue
        ret = cmd_process_queue(repo)
        assert ret == 0

        # Assert commit was ingested into DB
        conn = connect(db_path)
        commit = conn.execute("SELECT * FROM commits WHERE sha=?", (sha,)).fetchone()
        assert commit is not None
        assert commit["status"] == "unexplained"
        conn.close()

        # Assert BRIEFING.md was written
        storage_dir = get_workspace_storage_dir(repo)
        briefing_md = storage_dir / "BRIEFING.md"
        assert briefing_md.exists()
        content = briefing_md.read_text(encoding="utf-8")
        assert "# LearnLoop Session Briefing" in content
        assert "**Unexplained commits:** 1" in content

        # Run cmd_briefing (offline, no daemon)
        ret_briefing = cmd_briefing(repo)
        assert ret_briefing == 0


def test_exit_test_proving_background_process_did_work(tmp_path: Path):
    """Exit test proving background process did work BEFORE running briefing."""
    db_path = tmp_path / "test.db"
    repo = tmp_path / "repo"
    repo.mkdir()

    env = os.environ.copy()
    env["LEARNLOOP_DB"] = str(db_path)

    # 1. Init git repo
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Dev Tester"], cwd=repo, check=True)

    # 2. Run learnloop init
    init_res = subprocess.run(
        [sys.executable, "-m", "learnloop", "init", "--repo", str(repo), "--no-integrate"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert init_res.returncode == 0

    # 3. Create a commit
    (repo / "calc.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "calc.py"], cwd=repo, check=True)
    commit_res = subprocess.run(["git", "commit", "-m", "feat: add calculator function"], cwd=repo, check=True, env=env)

    # 4. Wait (polling, not a fixed sleep) for the detached hook + queue processor to finish
    ws_dir = get_workspace_storage_dir(repo)
    q_dir = ws_dir / "queue"

    def _background_done() -> bool:
        if not db_path.exists() or not (ws_dir / "BRIEFING.md").exists():
            return False
        if q_dir.exists() and list(q_dir.glob("*.json")):
            return False
        c = connect(db_path)
        try:
            return c.execute("SELECT COUNT(*) FROM commits").fetchone()[0] == 1
        finally:
            c.close()

    _wait_for(_background_done)

    # 5. BEFORE running briefing: ASSERT queue file is gone, commit exists in SQLite, BRIEFING.md exists!
    remaining_queue_files = list(q_dir.glob("*.json")) if q_dir.exists() else []
    assert len(remaining_queue_files) == 0, f"Expected queue to be empty, found: {remaining_queue_files}"

    briefing_file = ws_dir / "BRIEFING.md"
    assert briefing_file.exists(), "Expected BRIEFING.md to be created by background process before briefing command"

    assert db_path.exists()
    conn = connect(db_path)
    commits = conn.execute("SELECT * FROM commits").fetchall()
    conn.close()
    assert len(commits) == 1, "Expected commit to be ingested by background process"
    assert commits[0]["status"] == "unexplained"

    # 6. Now run learnloop briefing
    briefing_res = subprocess.run(
        [sys.executable, "-m", "learnloop", "briefing", "--repo", str(repo)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert briefing_res.returncode == 0
    assert "New commits: 1" in briefing_res.stdout


def test_fallback_when_background_spawn_disabled(tmp_path: Path):
    """When background spawn is disabled, commit stays in queue until briefing runs."""
    stop_daemon()
    db_path = tmp_path / "test.db"
    repo = tmp_path / "repo"
    repo.mkdir()

    env = os.environ.copy()
    env["LEARNLOOP_DB"] = str(db_path)
    env["LEARNLOOP_DISABLE_HOOK_SPAWN"] = "1"  # Disable background spawn

    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Dev Tester"], cwd=repo, check=True)

    subprocess.run(
        [sys.executable, "-m", "learnloop", "init", "--repo", str(repo), "--no-integrate"],
        env=env,
        check=True,
    )

    (repo / "calc.py").write_text("def sub(a, b): return a - b\n", encoding="utf-8")
    subprocess.run(["git", "add", "calc.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "feat: add subtraction"], cwd=repo, check=True, env=env)

    # The hook is detached, so wait for the queue entry to appear; then it MUST STAY because spawn was disabled.
    ws_dir = get_workspace_storage_dir(repo)
    q_dir = ws_dir / "queue"
    assert _wait_for(lambda: len(list(q_dir.glob("*.json"))) == 1), "hook never wrote the queue entry"
    time.sleep(1.0)  # grace period in which a (disabled) background processor would have consumed it
    queue_files = list(q_dir.glob("*.json"))
    assert len(queue_files) == 1, "Queue file should still exist when background spawn is disabled"

    # Now running learnloop briefing alone must ingest the queue and update briefing!
    briefing_res = subprocess.run(
        [sys.executable, "-m", "learnloop", "briefing", "--repo", str(repo)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert briefing_res.returncode == 0
    assert "New commits: 1" in briefing_res.stdout
    assert len(list(q_dir.glob("*.json"))) == 0, "Queue file should be ingested by briefing command"


def test_spawn_queue_processor_non_blocking_and_logs_failure(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    # Spawning on normal repo works non-blocking
    spawn_queue_processor(repo)

    # Force a failure in Popen and assert it logs to ~/.learnloop/logs/capture.log without raising
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    with patch.object(Path, "home", return_value=home_dir):
        with patch("subprocess.Popen", side_effect=OSError("Process limit exceeded")):
            spawn_queue_processor(repo)
            log_file = home_dir / ".learnloop" / "logs" / "capture.log"
            assert log_file.exists()
            assert "spawn_queue_processor failed" in log_file.read_text(encoding="utf-8")
