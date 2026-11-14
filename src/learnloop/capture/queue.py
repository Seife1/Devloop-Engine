"""Write (hook side) and ingest (server side) of the commit queue at <repo>/.learn/queue/.

The hook never talks to the server: the server is pull-based and may not be running.
Queue files are metadata only (sha, message, file paths), redacted, and idempotent by sha.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from pathlib import Path

from learnloop.capture.redaction import is_ignored, redact
from learnloop.config import Settings, get_workspace_storage_dir
from learnloop.domain import clock

log = logging.getLogger(__name__)
MAX_FILES_PER_COMMIT = 500
MAX_FILES_BACKFILL = 5000
MAX_LOCK_RETRIES = 3
_LOCK_RETRIES: dict[str, int] = {}


def queue_dir(repo: Path) -> Path:
    legacy = repo / ".learn" / "queue"
    if legacy.is_dir():
        return legacy
    d = get_workspace_storage_dir(repo) / "queue"
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_queue_entry(
    repo: Path,
    sha: str,
    message: str,
    files: list[str],
    committed_at: str,
    origin: str = "hook",
    kind: str = "commit",
    max_files: int = MAX_FILES_PER_COMMIT,
) -> Path:
    """Hook side / backfill side. Redacts first, writes atomically."""
    clean_kind = kind if kind in ("commit", "snapshot") else "commit"
    entry = {
        "sha": sha,
        "message": redact(message)[:500],
        "files": [f for f in files if not is_ignored(f)][:max_files],
        "committed_at": committed_at,
        "origin": origin,
        "kind": clean_kind,
    }
    d = queue_dir(repo)
    d.mkdir(parents=True, exist_ok=True)
    final = d / f"{sha}.json"
    tmp = d / f".{sha}.tmp"
    tmp.write_text(json.dumps(entry), encoding="utf-8")
    os.replace(tmp, final)
    return final


def ingest(conn: sqlite3.Connection, settings: Settings, project_id: str, repo: Path) -> dict[str, int]:
    """Server side. Redacts again, dedupes by sha, quarantines bad files instead of crashing.
    
    Requirements: 7.1, 24.7
    
    This function implements commit queue processing:
    1. Read JSON files from queue directory (isolated user storage or legacy .learn/queue/)
    2. Parse commit metadata with error handling
    3. Create commit records in database
    4. Create Queue_Entry records for reconciliation tracking
    5. Delete processed queue files after successful ingestion
    
    The Queue_Entry records enable reconciliation to track which commits have been
    matched with intents. They are marked as processed after reconciliation.
    """
    stats = {"ingested": 0, "duplicates": 0, "rejected": 0}
    target_dirs = [queue_dir(repo)]
    legacy_dir = repo / ".learn" / "queue"
    if legacy_dir.is_dir() and legacy_dir not in target_dirs:
        target_dirs.append(legacy_dir)

    for d in target_dirs:
        if not d.is_dir():
            continue
        for path in sorted(d.glob("*.json"))[: settings.max_queue_files]:
            try:
                if not path.is_file():
                    continue
                if path.stat().st_size > settings.max_queue_file_bytes:
                    raise ValueError("queue file too large")
                e = json.loads(path.read_text("utf-8"))
                sha, committed_at = str(e["sha"]), clock.iso(clock.parse(e["committed_at"]))
                files = [f for f in e["files"] if isinstance(f, str) and not is_ignored(f)]
                origin = str(e.get("origin", "hook"))
                if origin not in ("hook", "backfill"):
                    origin = "hook"
                kind = str(e.get("kind", "commit"))
                if kind not in ("commit", "snapshot"):
                    kind = "commit"

                # One snapshot per project: new snapshot replaces previous snapshot row
                verb = "REPLACE" if kind == "snapshot" else "IGNORE"
                if kind == "snapshot":
                    conn.execute("DELETE FROM commits WHERE project_id=? AND kind='snapshot'", (project_id,))
                cur = conn.execute(
                    f"INSERT OR {verb} INTO commits "
                    "(sha, project_id, message, files, committed_at, origin, kind) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (
                        sha,
                        project_id,
                        redact(str(e["message"]))[:500],
                        json.dumps(files),
                        committed_at,
                        origin,
                        kind,
                    ),
                )

                if cur.rowcount:
                    # Create Queue_Entry record for reconciliation (Requirement 7.1)
                    # This enables tracking which commits have been processed/matched with intents
                    import uuid
                    queue_entry_id = str(uuid.uuid4())
                    conn.execute(
                        "INSERT OR IGNORE INTO queue_entries "
                        "(id, project_id, commit_sha, processed, created_at) "
                        "VALUES (?, ?, ?, 0, datetime('now'))",
                        (queue_entry_id, project_id, sha),
                    )
                    stats["ingested"] += 1
                else:
                    stats["duplicates"] += 1

                conn.commit()
                _LOCK_RETRIES.pop(path.name, None)
                try:
                    path.unlink(missing_ok=True)
                except (FileNotFoundError, PermissionError):
                    pass
            except FileNotFoundError:
                _LOCK_RETRIES.pop(path.name, None)
                continue
            except PermissionError as exc:
                retries = _LOCK_RETRIES.get(path.name, 0) + 1
                _LOCK_RETRIES[path.name] = retries
                if retries >= MAX_LOCK_RETRIES:
                    log.warning(
                        "quarantining persistently locked/unreadable queue file %s after %d attempts: %s",
                        path.name,
                        retries,
                        exc,
                    )
                    try:
                        path.rename(path.with_suffix(".failed"))
                        stats["rejected"] += 1
                    except OSError:
                        pass
                    _LOCK_RETRIES.pop(path.name, None)
                else:
                    log.debug(
                        "queue file %s temporarily locked by another process (attempt %d/%d): %s",
                        path.name,
                        retries,
                        MAX_LOCK_RETRIES,
                        exc,
                    )
                continue
            except Exception as exc:  # noqa: BLE001 - one bad file must not block the rest
                _LOCK_RETRIES.pop(path.name, None)
                if not path.exists():
                    continue
                log.warning("rejecting queue file %s: %s", path.name, exc)
                try:
                    path.rename(path.with_suffix(".failed"))
                except OSError:
                    pass
                stats["rejected"] += 1
    return stats
