"""Knowledge items and explanation tracking service."""

from __future__ import annotations

import difflib
import json
import logging
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from learnloop.capture.redaction import redact
from learnloop.domain import clock
from learnloop.domain.depth import start_depth
from learnloop.domain.errors import NotFoundError, ValidationError
from learnloop.domain.path_utils import normalise_path
from learnloop.domain.staleness import compute_item_staleness
from learnloop.journal.concept_log import regenerate_concept_log
from learnloop.services.capture_service import require_project
from learnloop.services.profile_service import get_effective_profile
from learnloop.services.explanation_service import (
    calculate_explanation_depth,
    generate_quality_feedback,
    check_explain_schema_version,
)

log = logging.getLogger(__name__)

VALID_KINDS = {"component", "decision", "concept", "bug-fix"}
VALID_BANDS = {"basic", "intermediate", "advanced"}
VALID_STATUSES = {"unexplained", "shaky", "explained"}


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _auto_ingest(conn: sqlite3.Connection, project_id: str) -> None:
    """Ingest and reconcile queued commits before reading or updating baseline/staleness."""
    row = conn.execute("SELECT repo_path FROM projects WHERE id=?", (project_id,)).fetchone()
    if row:
        from learnloop.capture import queue
        from learnloop.config import Settings
        from learnloop.services import reconcile_service

        settings = Settings.load()
        queue.ingest(conn, settings, project_id, Path(row["repo_path"]))
        reconcile_service.reconcile(conn, project_id, settings.abandon_days)


def sync_project_files(conn: sqlite3.Connection, project_id: str) -> set[str]:
    """Scan and index repository tracked files into baseline snapshot in commits table.

    Populates baseline snapshot with origin='backfill' so that tour, manifests, entry candidates,
    and knowledge registration immediately recognize all repository files without requiring a new git commit.
    """
    row = conn.execute("SELECT repo_path FROM projects WHERE id=?", (project_id,)).fetchone()
    if not row:
        return set()
    repo_path = Path(row["repo_path"])
    if not repo_path.is_dir():
        return set()

    import hashlib
    import subprocess
    from learnloop.capture.redaction import is_ignored

    tracked_files: list[str] = []
    head_sha = "baseline"
    head_time = clock.iso(clock.utcnow())

    # 1. Try git ls-files first
    if (repo_path / ".git").is_dir():
        try:
            res = subprocess.run(
                ["git", "-C", str(repo_path), "ls-files"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            if res.returncode == 0:
                raw_tracked = [f.strip() for f in res.stdout.splitlines() if f.strip()]
                tracked_files = [normalise_path(f) for f in raw_tracked if not is_ignored(f)]

            # Extract HEAD sha and timestamp if available
            sha_res = subprocess.run(
                ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            if sha_res.returncode == 0 and sha_res.stdout.strip():
                head_sha = sha_res.stdout.strip()
                time_res = subprocess.run(
                    ["git", "-C", str(repo_path), "log", "-1", "--format=%cI", head_sha],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=5,
                )
                if time_res.returncode == 0 and time_res.stdout.strip():
                    try:
                        head_time = clock.iso(clock.parse(time_res.stdout.strip()))
                    except Exception:
                        pass
        except Exception as exc:
            log.debug("Git ls-files query failed in sync_project_files: %s", exc)

    # 2. Filesystem fallback if git returned no files or not a git repository
    if not tracked_files:
        found: list[str] = []
        try:
            for item in repo_path.rglob("*"):
                if len(found) >= 5000:
                    break
                if item.is_file():
                    try:
                        rel = item.relative_to(repo_path).as_posix()
                        if not is_ignored(rel):
                            found.append(rel)
                    except Exception:
                        pass
            tracked_files = [normalise_path(f) for f in found]
        except Exception as exc:
            log.debug("Filesystem scan failed in sync_project_files: %s", exc)

    if not tracked_files:
        return set()

    snapshot_sha = hashlib.sha1(f"learnloop:baseline:{project_id}:{head_sha}".encode()).hexdigest()
    files_json = json.dumps(sorted(set(tracked_files)))

    conn.execute(
        """INSERT INTO commits (sha, project_id, message, files, committed_at, status, origin)
           VALUES (?, ?, 'learnloop: baseline repository files', ?, ?, 'verified', 'backfill')
           ON CONFLICT(sha) DO UPDATE SET files=excluded.files, committed_at=excluded.committed_at""",
        (snapshot_sha, project_id, files_json, head_time),
    )
    conn.commit()
    return set(tracked_files)


def get_all_known_paths(conn: sqlite3.Connection, project_id: str) -> set[str]:
    """Retrieve union of all paths appearing in commits for this project (any origin).

    If no commits have been recorded yet, automatically indexes repository tracked files.
    """
    rows = conn.execute("SELECT files FROM commits WHERE project_id=?", (project_id,)).fetchall()
    known: set[str] = set()
    for r in rows:
        try:
            paths = json.loads(r["files"])
            if isinstance(paths, list):
                for p in paths:
                    if isinstance(p, str):
                        known.add(p)
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to decode commit files JSON in get_all_known_paths: %s", exc)
            continue

    if not known:
        known = sync_project_files(conn, project_id)

    return known


def register_knowledge_item(
    conn: sqlite3.Connection,
    project_id: str,
    key: str,
    title: str,
    kind: str,
    band: str,
    files: list[str],
    summary: str,
    tags: list[str] | None = None,
    symbols: list[str] | list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Register or update a knowledge item for the project.

    Idempotent on (project_id, key). Redacts free text, validates files against known project paths.
    """
    project = require_project(conn, project_id)

    key_clean = key.strip()
    if not key_clean:
        raise ValidationError("Key cannot be empty.")

    kind_clean = kind.strip().lower()
    if kind_clean not in VALID_KINDS:
        raise ValidationError(f"Invalid kind {kind!r}. Expected one of: {sorted(VALID_KINDS)}")

    band_clean = band.strip().lower()
    if band_clean not in VALID_BANDS:
        raise ValidationError(f"Invalid band {band!r}. Expected one of: {sorted(VALID_BANDS)}")

    if not files or not (1 <= len(files) <= 12):
        raise ValidationError(f"Files list must contain between 1 and 12 paths, got {len(files)}.")

    cleaned_tags = [redact(t.strip()) for t in (tags or []) if t.strip()]
    if len(cleaned_tags) > 5:
        raise ValidationError("At most 5 tags allowed per item.")

    if len(summary.strip()) > 600:
        raise ValidationError(f"Summary exceeds 600 characters ({len(summary.strip())} chars).")

    # Normalise paths
    norm_files: list[str] = list(dict.fromkeys(normalise_path(f) for f in files))

    # Verify paths exist in project's known commits
    known_paths = get_all_known_paths(conn, project_id)
    missing = [p for p in norm_files if p not in known_paths]
    if missing:
        # Check if missing files exist on disk in project repository
        repo_row = conn.execute("SELECT repo_path FROM projects WHERE id=?", (project_id,)).fetchone()
        if repo_row:
            repo_path = Path(repo_row["repo_path"])
            on_disk = [p for p in missing if (repo_path / p).is_file()]
            if on_disk:
                # Refresh baseline index and update known_paths
                synced = sync_project_files(conn, project_id)
                known_paths.update(synced)
                missing = [p for p in norm_files if p not in known_paths and not (repo_path / p).is_file()]

    if missing:
        candidates: dict[str, list[str]] = {
            m: difflib.get_close_matches(m, sorted(known_paths), n=8) for m in missing
        }
        raise ValidationError(
            f"File(s) {missing} not found in project commits. Closest known paths: {candidates}"
        )

    # Redact free text
    title_redacted = redact(title.strip())
    summary_redacted = redact(summary.strip())

    now_s = clock.iso(now or clock.utcnow())

    existing = conn.execute(
        "SELECT * FROM knowledge_items WHERE project_id=? AND key=?", (project_id, key_clean)
    ).fetchone()

    if existing:
        item_id = existing["id"]
        conn.execute(
            "UPDATE knowledge_items SET title=?, kind=?, band=?, summary=?, updated_at=?"
            " WHERE id=?",
            (title_redacted, kind_clean, band_clean, summary_redacted, now_s, item_id),
        )
        conn.execute("DELETE FROM item_files WHERE item_id=?", (item_id,))
        conn.execute("DELETE FROM item_tags WHERE item_id=?", (item_id,))
        status = existing["status"]
        depth = existing["depth"]
        created = False
    else:
        profile = get_effective_profile(conn, project_id)
        item_id = _new_id()
        depth = start_depth(profile["level"])
        status = "unexplained"
        conn.execute(
            "INSERT INTO knowledge_items (id, project_id, key, title, kind, band, summary, status,"
            " depth, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                item_id,
                project_id,
                key_clean,
                title_redacted,
                kind_clean,
                band_clean,
                summary_redacted,
                status,
                depth,
                now_s,
                now_s,
            ),
        )
        created = True

    conn.executemany(
        "INSERT INTO item_files (item_id, path) VALUES (?,?)",
        [(item_id, p) for p in norm_files],
    )
    if cleaned_tags:
        conn.executemany(
            "INSERT INTO item_tags (item_id, tag) VALUES (?,?)",
            [(item_id, t) for t in dict.fromkeys(cleaned_tags)],
        )

    # CodeGraph AST symbol anchoring (if item_symbols table is present)
    anchored_symbols: list[dict[str, Any]] = []
    has_symbols_table = bool(
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='item_symbols'").fetchone()
    )
    if has_symbols_table:
        conn.execute("DELETE FROM item_symbols WHERE item_id=?", (item_id,))
        try:
            from learnloop.services.codegraph_service import CodeGraphService
            repo_p = Path(project["repo_path"])
            cg = CodeGraphService(repo_p)

            target_symbols: list[dict[str, Any]] = []
            if symbols:
                for s in symbols:
                    if isinstance(s, dict):
                        target_symbols.append({
                            "name": str(s.get("name", "")).strip(),
                            "type": str(s.get("type", "unknown")),
                            "file": str(s.get("file", norm_files[0])),
                            "line_start": s.get("line_start"),
                            "line_end": s.get("line_end"),
                            "signature": s.get("signature"),
                        })
                    elif isinstance(s, str) and s.strip():
                        sym_info = cg.get_symbol(s.strip()) if cg.is_available else None
                        if sym_info:
                            target_symbols.append({
                                "name": s.strip(),
                                "type": str(sym_info.get("type", "unknown")),
                                "file": str(sym_info.get("file", norm_files[0])),
                                "line_start": sym_info.get("line"),
                                "line_end": sym_info.get("end_line"),
                                "signature": sym_info.get("signature"),
                            })
                        else:
                            target_symbols.append({
                                "name": s.strip(),
                                "type": "unknown",
                                "file": norm_files[0],
                                "line_start": None,
                                "line_end": None,
                                "signature": None,
                            })
            elif cg.is_available:
                # Auto-extract top symbols defined in the item's files
                for f in norm_files:
                    for sym in cg.get_symbols_in_file(f):
                        if len(target_symbols) >= 8:
                            break
                        target_symbols.append({
                            "name": sym["name"],
                            "type": str(sym.get("type", "unknown")),
                            "file": f,
                            "line_start": sym.get("line"),
                            "line_end": sym.get("end_line"),
                            "signature": sym.get("signature"),
                        })

            for ts in target_symbols:
                if ts["name"]:
                    sym_id = _new_id()
                    conn.execute(
                        "INSERT INTO item_symbols (id, item_id, symbol_name, symbol_type, file_path, line_start, line_end, signature, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            sym_id,
                            item_id,
                            ts["name"],
                            ts["type"],
                            ts["file"],
                            ts.get("line_start"),
                            ts.get("line_end"),
                            ts.get("signature"),
                            now_s,
                        ),
                    )
                    anchored_symbols.append(ts)
        except Exception as exc:
            log.debug("CodeGraph symbol anchoring skipped: %s", exc)

    conn.commit()

    written = regenerate_concept_log(conn, project_id, project["repo_path"])

    result_payload: dict[str, Any] = {
        "id": item_id,
        "project_id": project_id,
        "key": key_clean,
        "title": title_redacted,
        "kind": kind_clean,
        "band": band_clean,
        "status": status,
        "depth": depth,
        "files": norm_files,
        "tags": cleaned_tags,
        "summary": summary_redacted,
        "created": created,
        "concept_log_written": written,
    }
    if anchored_symbols:
        result_payload["symbols"] = anchored_symbols
    return result_payload


def record_explanation(
    conn: sqlite3.Connection,
    project_id: str,
    key: str,
    learner_text: str,
    score: float,
    audience: str | None = None,
    depth: int | None = None,
    explanation_id: int | None = None,
    self_rating: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Grade and record learner explain-back.

    Auto-ingests queue first so baseline commit matches reality.
    Redacts text, validates non-empty learner_text, updates status & depth, and updates baseline commit.
    """
    _auto_ingest(conn, project_id)
    project = require_project(conn, project_id)

    cleaned_text = learner_text.strip()
    if not cleaned_text:
        raise ValidationError("learner_text cannot be empty.")

    if not (0.0 <= score <= 1.0):
        raise ValidationError(f"Score must be between 0.0 and 1.0, got {score}")

    if self_rating is not None and not (1 <= self_rating <= 5):
        raise ValidationError(f"self_rating must be between 1 and 5, got {self_rating}")

    item = conn.execute(
        "SELECT * FROM knowledge_items WHERE project_id=? AND key=?", (project_id, key.strip())
    ).fetchone()
    if not item:
        raise NotFoundError(f"Knowledge item with key {key!r} not found in project {project_id!r}.")

    item_id = item["id"]

    # Check idempotency if explanation_id passed
    if explanation_id is not None:
        existing_exp = conn.execute(
            "SELECT * FROM explanations WHERE id=?", (explanation_id,)
        ).fetchone()
        if existing_exp:
            exp_rating = (
                existing_exp["self_rating"]
                if "self_rating" in existing_exp.keys()
                else None
            )
            return {
                "explanation_id": existing_exp["id"],
                "item_id": item_id,
                "key": item["key"],
                "score": existing_exp["score"],
                "self_rating": exp_rating,
                "status": item["status"],
                "depth": item["depth"],
                "created": False,
                "concept_log_written": True,
            }

    profile = get_effective_profile(conn, project_id)
    now_s = clock.iso(now or clock.utcnow())
    redacted_text = redact(cleaned_text)
    
    # Calculate explanation depth score (0.0-1.0) based on text analysis
    # Requirements: 10.3, 10.4
    explanation_depth_score = calculate_explanation_depth(cleaned_text)
    
    # Generate quality feedback if depth is low
    # Requirement: 10.7
    quality_feedback = generate_quality_feedback(explanation_depth_score, self_rating)

    # Determine status & depth transitions
    new_status = "explained" if score >= 0.8 else "shaky"
    curr_depth = int(item["depth"])
    target_depth = depth if depth is not None else curr_depth
    if target_depth < 1 or target_depth > 5:
        raise ValidationError(f"Depth {target_depth} out of range (1..5).")
    new_depth = max(curr_depth, target_depth)

    # Find newest ingested git commit for project (exclude synthetic snapshot)
    newest_commit = conn.execute(
        "SELECT sha, committed_at FROM commits WHERE project_id=?"
        " AND kind = 'commit'"
        " ORDER BY committed_at DESC, sha DESC LIMIT 1",
        (project_id,),
    ).fetchone()

    baseline_commit = newest_commit["sha"] if newest_commit else None
    baseline_committed_at = newest_commit["committed_at"] if newest_commit else None

    # Insert explanation
    chosen_audience = audience.strip().lower() if audience else profile["audience"]
    if explanation_id is not None:
        conn.execute(
            "INSERT INTO explanations "
            "(id, item_id, audience, depth, learner_text, score, self_rating, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (
                explanation_id,
                item_id,
                chosen_audience,
                new_depth,
                redacted_text,
                score,
                self_rating,
                now_s,
            ),
        )
        rec_exp_id = explanation_id
    else:
        cur = conn.execute(
            "INSERT INTO explanations "
            "(item_id, audience, depth, learner_text, score, self_rating, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (
                item_id,
                chosen_audience,
                new_depth,
                redacted_text,
                score,
                self_rating,
                now_s,
            ),
        )
        rec_exp_id = int(cur.lastrowid or 0)

    # Update knowledge item
    conn.execute(
        "UPDATE knowledge_items SET status=?, depth=?, baseline_commit=?, baseline_committed_at=?,"
        " updated_at=? WHERE id=?",
        (new_status, new_depth, baseline_commit, baseline_committed_at, now_s, item_id),
    )

    # Initialize review schedule if item_reviews table exists
    has_rev_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='item_reviews'"
    ).fetchone()
    if has_rev_table:
        from learnloop.domain.scheduling import initial_schedule

        rev_exists = conn.execute("SELECT 1 FROM item_reviews WHERE item_id=?", (item_id,)).fetchone()
        if not rev_exists:
            init_st = initial_schedule(now=now, is_stale=False)
            conn.execute(
                "INSERT INTO item_reviews (item_id, interval_days, ease, reps, due_at, last_reviewed_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    item_id,
                    init_st.interval_days,
                    init_st.ease,
                    init_st.reps,
                    init_st.due_at,
                    init_st.last_reviewed_at,
                ),
            )

    # Verify schema version and mirror into explain_attempts as legacy unverified (excluded from defensibility view)
    check_explain_schema_version(conn)
    quality_score = max(0, min(5, round(score * 5)))
    gap = (self_rating - quality_score) if self_rating is not None else None
    conn.execute(
        "INSERT INTO explain_attempts "
        "(id, project_id, item_key, item_id, question, learner_answer, confidence, status, submitted_quality, quality, score, confidence_gap, key_points_json, rubric_json, grader, mastery_label, created_at, graded_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'graded', ?, ?, ?, ?, NULL, NULL, 'legacy', 'legacy-unverified', ?, ?)",
        (f"exp_{uuid.uuid4().hex[:12]}", project_id, item["key"], item_id, None, redacted_text, self_rating, quality_score, quality_score, score, gap, now_s, now_s),
    )

    conn.commit()

    written = regenerate_concept_log(conn, project_id, project["repo_path"])

    result = {
        "explanation_id": rec_exp_id,
        "item_id": item_id,
        "key": item["key"],
        "status": new_status,
        "depth": new_depth,
        "score": score,
        "self_rating": self_rating,
        "baseline_commit": baseline_commit,
        "baseline_committed_at": baseline_committed_at,
        "created": True,
        "concept_log_written": written,
        "explanation_depth_score": explanation_depth_score,  # Requirement: 10.4
    }
    
    # Add quality feedback if needed (Requirement: 10.7)
    if quality_feedback["needs_improvement"]:
        result["quality_feedback"] = quality_feedback
    
    return result


def list_items(
    conn: sqlite3.Connection,
    project_id: str,
    band: str | None = None,
    status: str | None = None,
    limit: int = 30,
    cursor: str | None = None,
    detailed: bool = False,
) -> dict[str, Any]:
    """List knowledge items for a project, bounded summary <= 160 chars."""
    require_project(conn, project_id)
    clamped_limit = min(max(1, limit), 30)

    query = "SELECT * FROM knowledge_items WHERE project_id=?"
    params: list[Any] = [project_id]

    if band:
        query += " AND band=?"
        params.append(band.strip().lower())
    if status:
        query += " AND status=?"
        params.append(status.strip().lower())
    if cursor:
        query += " AND key > ?"
        params.append(cursor.strip())

    query += " ORDER BY key ASC LIMIT ?"
    params.append(clamped_limit + 1)

    rows = conn.execute(query, params).fetchall()
    has_more = len(rows) > clamped_limit
    selected_rows = rows[:clamped_limit]

    items: list[dict[str, Any]] = []
    for r in selected_rows:
        item_id = r["id"]
        files = [
            f["path"]
            for f in conn.execute(
                "SELECT path FROM item_files WHERE item_id=? ORDER BY path ASC", (item_id,)
            ).fetchall()
        ]
        tags = [
            t["tag"]
            for t in conn.execute(
                "SELECT tag FROM item_tags WHERE item_id=? ORDER BY tag ASC", (item_id,)
            ).fetchall()
        ]
        summary_short = r["summary"][:160]
        latest_exp = conn.execute(
            "SELECT self_rating FROM explanations WHERE item_id=? ORDER BY created_at DESC, id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
        self_rating = (
            latest_exp["self_rating"]
            if latest_exp and "self_rating" in latest_exp.keys()
            else None
        )
        item_dict: dict[str, Any] = {
            "key": r["key"],
            "title": r["title"],
            "kind": r["kind"],
            "band": r["band"],
            "status": r["status"],
            "depth": r["depth"],
            "summary": summary_short,
            "file_count": len(files),
            "tags": tags,
            "self_rating": self_rating,
        }
        if detailed:
            item_dict["id"] = item_id
            item_dict["files"] = files
            item_dict["baseline_commit"] = r["baseline_commit"]
            item_dict["baseline_committed_at"] = r["baseline_committed_at"]
        items.append(item_dict)

    next_cursor = selected_rows[-1]["key"] if has_more and selected_rows else None

    return {
        "items": items,
        "next_cursor": next_cursor,
        "count": len(items),
    }


def list_stale_items(
    conn: sqlite3.Connection,
    project_id: str,
    ingest: bool = True,
) -> dict[str, Any]:
    """Find and return all stale knowledge items for the project.

    Auto-ingests queue first if ingest=True so findings reflect current git state.
    """
    if ingest:
        _auto_ingest(conn, project_id)
    require_project(conn, project_id)

    items = conn.execute(
        "SELECT * FROM knowledge_items WHERE project_id=? AND status IN ('explained', 'shaky')",
        (project_id,),
    ).fetchall()

    commit_rows = conn.execute(
        "SELECT sha, message, committed_at, files FROM commits WHERE project_id=?"
        " AND kind = 'commit' ORDER BY committed_at DESC",
        (project_id,),
    ).fetchall()

    commits: list[dict[str, Any]] = []
    for c in commit_rows:
        try:
            flist = json.loads(c["files"])
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to decode commit files JSON in list_commits: %s", exc)
            flist = []
        commits.append(
            {
                "sha": c["sha"],
                "message": c["message"],
                "committed_at": c["committed_at"],
                "files": flist,
            }
        )

    stale_items: list[dict[str, Any]] = []
    
    # Initialize CodeGraph service if available
    cg = None
    try:
        from learnloop.services.codegraph_service import CodeGraphService
        proj_row = conn.execute("SELECT repo_path FROM projects WHERE id=?", (project_id,)).fetchone()
        if proj_row and proj_row["repo_path"]:
            cg = CodeGraphService(Path(proj_row["repo_path"]))
    except Exception as exc:
        log.debug("CodeGraph service init skipped in list_stale_items: %s", exc)

    has_symbols_table = bool(
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='item_symbols'").fetchone()
    )

    for item in items:
        item_files = [
            f["path"]
            for f in conn.execute(
                "SELECT path FROM item_files WHERE item_id=? ORDER BY path ASC", (item["id"],)
            ).fetchall()
        ]

        item_symbols: list[str] = []
        if has_symbols_table:
            item_symbols = [
                r["symbol_name"]
                for r in conn.execute(
                    "SELECT symbol_name FROM item_symbols WHERE item_id=?", (item["id"],)
                ).fetchall()
            ]

        staleness_info = None
        drift_type = "file_overlap"
        impacted_symbols: list[str] = []
        causal_symbols: list[str] = []

        if cg and cg.is_available and item_symbols and item["baseline_committed_at"]:
            cg_changing: list[dict[str, Any]] = []
            for c in commits:
                c_at = str(c.get("committed_at", ""))
                if c_at <= str(item["baseline_committed_at"]):
                    continue
                c_files = c.get("files", [])
                if not c_files:
                    continue
                mod_syms = cg.get_modified_symbols_in_files(c_files)
                if not mod_syms:
                    continue
                direct_hits = set(item_symbols) & set(mod_syms)
                blast_radius = cg.get_blast_radius(mod_syms)
                transitive_hits = set(item_symbols) & blast_radius

                if direct_hits or transitive_hits:
                    hit_drift = "symbol_direct" if direct_hits else "transitive_blast_radius"
                    hits = sorted(direct_hits | transitive_hits)
                    cg_changing.append({
                        "sha": str(c.get("sha", "")),
                        "message": str(c.get("message", "")),
                        "committed_at": c_at,
                        "drift_type": hit_drift,
                        "impacted_symbols": hits,
                        "causal_symbols": sorted(mod_syms),
                        "matched_files": c_files,
                    })
                    try:
                        for s in direct_hits:
                            conn.execute(
                                "INSERT OR REPLACE INTO commit_impacted_symbols (sha, project_id, symbol_name, file_path, change_type) "
                                "VALUES (?, ?, ?, ?, 'direct')",
                                (c["sha"], project_id, s, c_files[0]),
                            )
                        for s in transitive_hits:
                            conn.execute(
                                "INSERT OR REPLACE INTO commit_impacted_symbols (sha, project_id, symbol_name, file_path, change_type) "
                                "VALUES (?, ?, ?, ?, 'transitive')",
                                (c["sha"], project_id, s, c_files[0]),
                            )
                        conn.commit()
                    except Exception:
                        pass

            if cg_changing:
                staleness_info = {
                    "baseline_commit": item["baseline_commit"],
                    "baseline_committed_at": item["baseline_committed_at"],
                    "changing_commits": cg_changing[:5],
                }
                drift_type = cg_changing[0].get("drift_type", "symbol_direct")
                impacted_symbols = cg_changing[0].get("impacted_symbols", [])
                causal_symbols = cg_changing[0].get("causal_symbols", [])

        # Fallback to standard file-level staleness computation if no CodeGraph hit
        if not staleness_info:
            staleness_info = compute_item_staleness(
                status=item["status"],
                item_files=item_files,
                baseline_commit=item["baseline_commit"],
                baseline_committed_at=item["baseline_committed_at"],
                commits=commits,
            )

        if staleness_info:
            stale_dict: dict[str, Any] = {
                "key": item["key"],
                "title": item["title"],
                "files": item_files,
                "baseline_commit": staleness_info["baseline_commit"],
                "baseline_committed_at": staleness_info["baseline_committed_at"],
                "changing_commits": staleness_info["changing_commits"],
                "drift_type": drift_type,
            }
            if impacted_symbols:
                stale_dict["impacted_symbols"] = impacted_symbols
            if causal_symbols:
                stale_dict["causal_symbols"] = causal_symbols
            if item_symbols:
                stale_dict["anchored_symbols"] = item_symbols
            stale_items.append(stale_dict)

    return {
        "stale_items": stale_items,
        "count": len(stale_items),
    }


def generate_item_explanation_prompt(
    conn: sqlite3.Connection,
    project_id: str,
    key: str,
    max_context_lines: int = 50,
) -> dict[str, Any]:
    """Generate explanation prompt for a knowledge item.
    
    Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8
    
    Args:
        conn: Database connection
        project_id: Project ID
        key: Knowledge item key
        max_context_lines: Maximum lines of code context to include (default 50)
        
    Returns:
        dict with prompt text, questions, and metadata
        
    Raises:
        NotFoundError: If knowledge item not found
    """
    from learnloop.services.explanation_service import generate_explanation_prompt
    
    require_project(conn, project_id)
    
    # Fetch the knowledge item
    item = conn.execute(
        "SELECT * FROM knowledge_items WHERE project_id=? AND key=?",
        (project_id, key.strip()),
    ).fetchone()
    
    if not item:
        raise NotFoundError(f"Knowledge item with key {key!r} not found in project {project_id!r}.")
    
    # Fetch tracked files from item_files table
    files_rows = conn.execute(
        "SELECT path FROM item_files WHERE item_id=? ORDER BY path",
        (item["id"],)
    ).fetchall()
    files = [row["path"] for row in files_rows]
    
    # Try to extract code context from tracked files
    # Requirement: 8.2 - Extract code snippets from exposure files (max 50 lines)
    code_context = None
    if files:
        try:
            # Get the first file's content as context
            first_file = Path(files[0])
            if first_file.exists() and first_file.is_file():
                with open(first_file, 'r', encoding='utf-8', errors='ignore') as f:
                    lines = f.readlines()
                    # Limit to max_context_lines
                    if len(lines) > max_context_lines:
                        code_context = ''.join(lines[:max_context_lines])
                    else:
                        code_context = ''.join(lines)
        except (OSError, IOError) as exc:
            # If file read fails, log warning and continue without context
            log.warning("Could not read code context from %s: %s", first_file, exc)
    
    # Generate the prompt
    # Requirements: 8.3, 8.4, 8.5, 8.6, 8.7, 8.8
    prompt_data = generate_explanation_prompt(
        item_key=item["key"],
        item_title=item["title"],
        item_kind=item["kind"],
        item_band=item["band"],
        tracked_files=files,
        code_context=code_context,
        max_context_lines=max_context_lines,
    )

    # Enrich with CodeGraph AST symbols and call trace/relationships if available
    try:
        from learnloop.services.codegraph_service import CodeGraphService
        repo_p = Path(require_project(conn, project_id)["repo_path"])
        cg = CodeGraphService(repo_p)
        if cg.is_available:
            sym_rows = conn.execute(
                "SELECT symbol_name FROM item_symbols WHERE item_id=? ORDER BY rowid ASC", (item["id"],)
            ).fetchall()
            syms = [r["symbol_name"] for r in sym_rows]
            if not syms and files:
                syms = [s["name"] for s in cg.get_symbols_in_file(files[0])[:5]]
            if len(syms) >= 2:
                trace = cg.get_call_trace(syms[0], syms[-1])
                if not trace and len(syms) == 2:
                    # In case caller/callee order was inverted in declaration
                    trace = cg.get_call_trace(syms[-1], syms[0])
                if trace:
                    prompt_data["call_trace"] = trace
                    prompt_data["trace_challenge"] = (
                        f"Describe the call path from '{trace[0]}' to '{trace[-1]}': {' -> '.join(trace)}"
                    )
            elif len(syms) == 1:
                callers = [c["name"] for c in cg.get_callers(syms[0])[:4]]
                callees = [c["name"] for c in cg.get_callees(syms[0])[:4]]
                if callers or callees:
                    prompt_data["call_relationships"] = {"callers": callers, "callees": callees}
            if syms:
                prompt_data["anchored_symbols"] = syms
    except Exception as exc:
        log.debug("CodeGraph prompt enrichment skipped: %s", exc)
    
    return prompt_data
