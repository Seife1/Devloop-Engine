"""SQLite connection + forward-only migrations (PRAGMA user_version).

Losing a learner's history is the worst bug this product can have, so schema changes are
numbered SQL files applied in order and never edited after release.
"""

from __future__ import annotations

import logging
import sqlite3
import sys
import time
from contextlib import contextmanager
from importlib import resources
from pathlib import Path

from learnloop.taxonomy.loader import load_skills

log = logging.getLogger(__name__)


@contextmanager
def _migration_lock(path: Path | None, timeout: float = 60.0):
    """Cross-process lock serializing migrations for one database file.

    A SQLite transaction cannot span `executescript` (it commits any open transaction), so the
    "check version, then apply migration" sequence needs its own lock. Without it, two processes
    can both pass the version check and the second re-runs an `ALTER TABLE` (duplicate column).
    In-memory databases (path is None) need no lock.
    """
    if path is None:
        yield
        return
    lock_path = path.parent / f"{path.name}.migrate.lock"
    fh = open(lock_path, "a+b")
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"Timed out waiting for migration lock {lock_path}")
                time.sleep(0.05)
        try:
            yield
        finally:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        fh.close()


def _backup_if_needed(conn: sqlite3.Connection, path: Path, current_version: int) -> None:
    """Backup the DB before applying migrations. One backup per source version."""
    if current_version == 0:
        return
    backup = path.parent / f"{path.name}.bak-v{current_version}"
    if backup.exists():
        return
    try:
        bck = sqlite3.connect(backup)
        try:
            conn.backup(bck)
        finally:
            bck.close()
        log.info("backed up %s -> %s", path.name, backup.name)
    except (OSError, sqlite3.Error) as exc:
        log.warning("could not back up database: %s", exc)


def migrate(conn: sqlite3.Connection, path: Path | None = None) -> None:
    """Apply any pending forward-only migrations with process-safe atomic concurrency."""
    conn.execute("PRAGMA busy_timeout=30000")
    files = sorted(
        (p for p in resources.files("learnloop.persistence.migrations").iterdir() if p.name.endswith(".sql")),
        key=lambda p: p.name,
    )
    if not files:
        return

    max_available = max(int(f.name.split("_", 1)[0]) for f in files)
    current: int = conn.execute("PRAGMA user_version").fetchone()[0]
    if current >= max_available:
        return

    with _migration_lock(path):
        # Re-read under the lock: another process may have migrated while we waited.
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        pending = [f for f in files if int(f.name.split("_", 1)[0]) > current]
        if not pending:
            return
        if path is not None:
            _backup_if_needed(conn, path, current)
        _apply_pending(conn, pending)


def _apply_pending(conn: sqlite3.Connection, pending: list) -> None:
    for f in pending:
        version = int(f.name.split("_", 1)[0])
        
        # Check current version under immediate lock
        conn.execute("BEGIN IMMEDIATE")
        try:
            cur_version = conn.execute("PRAGMA user_version").fetchone()[0]
            if cur_version >= version:
                conn.execute("COMMIT")
                continue
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise

        # Apply migration atomically in its own BEGIN IMMEDIATE ... COMMIT block
        script_text = f.read_text("utf-8")
        tx_script = (
            f"PRAGMA foreign_keys=OFF;\n"
            f"BEGIN IMMEDIATE;\n"
            f"{script_text}\n"
            f"PRAGMA user_version={version};\n"
            f"COMMIT;\n"
            f"PRAGMA foreign_keys=ON;\n"
        )
        conn.executescript(tx_script)

        # Run Python-based migrations if they exist
        if version == 14:
            try:
                from learnloop.persistence.migrations import migration_014_mcp_native_helpers
                migration_014_mcp_native_helpers.apply_python_migrations(conn)
                log.info("Applied Python migrations for version 14")
            except ImportError:
                log.warning("Python migrations for version 14 not found")
            except Exception as e:
                log.error(f"Failed to apply Python migrations for version 14: {e}")


def seed_taxonomy(conn: sqlite3.Connection) -> None:
    try:
        row = conn.execute("SELECT COUNT(*) FROM skills").fetchone()
        if row and row[0] > 0:
            return
    except sqlite3.OperationalError:
        pass

    conn.executemany(
        "INSERT OR IGNORE INTO skills (id, name, parent_id) VALUES (:id, :name, :parent_id)",
        sorted(load_skills(), key=lambda s: str(s["id"]).count(".")),  # parents first
    )
    conn.commit()


def connect(path: Path | str) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    # Switching a brand-new database to WAL needs a brief exclusive lock, which can fail
    # immediately (ignoring busy_timeout) when several processes create it at once.
    for attempt in range(100):
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            break
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or attempt == 99:
                raise
            time.sleep(0.05)
    conn.execute("PRAGMA busy_timeout=30000")
    migrate(conn, path)
    seed_taxonomy(conn)
    return conn
