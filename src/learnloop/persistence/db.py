"""SQLite connection + forward-only migrations (PRAGMA user_version).

Losing a learner's history is the worst bug this product can have, so schema changes are
numbered SQL files applied in order and never edited after release.
"""

from __future__ import annotations

import logging
import sqlite3
from importlib import resources
from pathlib import Path

from learnloop.taxonomy.loader import load_skills

log = logging.getLogger(__name__)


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

    # Check pending migrations
    pending = [f for f in files if int(f.name.split("_", 1)[0]) > current]
    if not pending:
        return

    # Backup outside write transaction if needed
    if path is not None:
        _backup_if_needed(conn, path, current)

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
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    migrate(conn, path)
    seed_taxonomy(conn)
    return conn
