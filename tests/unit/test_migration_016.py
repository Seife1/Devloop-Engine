"""Tests for migration 016: atomic migration runner, checksum guard, and schema validation."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
from importlib import resources
from pathlib import Path
from unittest.mock import patch
import pytest

from learnloop.domain.errors import ValidationError
from learnloop.persistence.db import connect, migrate
from learnloop.services import explanation_service, knowledge_service


# Ground truth checksums for immutable migrations 001 through 015
IMMUTABLE_MIGRATION_CHECKSUMS = {
    "001_init.sql": "d61bc200773b5d851c3739ce02107a4982b1de9afe130cef37b17f2a54ddf96f",
    "002_quizzes.sql": "2f86a61c2c16763c933906b0e524d7634a5d7caa4da8453e9ac5dedde71843c5",
    "003_intent_files.sql": "e11fb7235cfd5b12d002046a1b6d6e1e59c33a4f846a69530d9af1c15db6c92b",
    "004_grounded_quizzes.sql": "c9f6c3f00d5e9f6fedf0d3e487cecacfda7abe6a4413fc937f2d36171d19d77b",
    "005_proposed_skills.sql": "e941550a42d3102c5633673729cb633eead8b8ae002b04a0bfafbe454e9b97b4",
    "006_commit_origin.sql": "de0502feb268349cc4b63a4851ab01ea3afe6a54143e3031bbcc5a17cf64f4ff",
    "007_knowledge_items.sql": "e26542e1852d60902bdf6dd686a6990bb73fb3f1b26dad22d8af8177ca276bed",
    "008_spaced_reviews.sql": "da9be451b41f4026bad4a4ff8a8519513e0008889480fbe943ec2992f72069bd",
    "009_commit_kind.sql": "814b790471b17cc1490edf1f6e01895cef8b44aa56f5d873d38aaecbdefed2a9",
    "010_clean_legacy_snapshots.sql": "2126ea6c5accb6d26108901614e26702923f6e62a2a87a94ae4deb8f3d1a7bb4",
    "011_project_scoping_and_ratings.sql": "fe827f7b4ec1b80bd3e447b284544976695a590f5d941cfb201adfc896c52d1e",
    "012_project_technologies.sql": "aa26c9a25532c71889f766b0d99570c9282f64e4d2e0bf6bb1112fc452253807",
    "013_project_facts.sql": "5be87777644293c02ef934957287fbb06cdbb15deb47340a9d79993c23492f1e",
    "014_mcp_native_redesign.sql": "1e1c5affa2cf68a5a6b19145a31836ef5e453e085a4688eaba09088b519e5355",
    "015_explain_back_rubrics.sql": "12b33099b745da16b8d9bad266ddd180f5c172951e97850af0691b1adfda8820",
}


def test_migrations_001_to_015_checksum_guard():
    """Ensure released migrations 001-015 are never modified in-place."""
    for filename, expected_hash in IMMUTABLE_MIGRATION_CHECKSUMS.items():
        res = resources.files("learnloop.persistence.migrations").joinpath(filename)
        assert res.is_file(), f"Migration file {filename} is missing"
        data = res.read_bytes().replace(b"\r\n", b"\n")
        actual_hash = hashlib.sha256(data).hexdigest()
        assert actual_hash == expected_hash, (
            f"Checksum mismatch for released migration {filename}!\n"
            f"Expected: {expected_hash}\n"
            f"Got:      {actual_hash}\n"
            "Released migrations must never be modified. Add a new migration instead."
        )


def _setup_v15_db(db_path: Path) -> sqlite3.Connection:
    """Create a database migrated up to 015 using original 015 schema."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=OFF")
    
    files = sorted(
        (p for p in resources.files("learnloop.persistence.migrations").iterdir() if p.name.endswith(".sql")),
        key=lambda p: p.name,
    )
    for f in files:
        ver = int(f.name.split("_", 1)[0])
        if ver <= 15:
            conn.executescript(f.read_text("utf-8"))
            conn.execute(f"PRAGMA user_version={ver}")
            conn.commit()

    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def test_upgrade_from_015_to_016(tmp_path: Path):
    """Test full upgrade from original 015 to 016 with data preservation and backfilling."""
    db_file = tmp_path / "test_upgrade.db"
    conn = _setup_v15_db(db_file)

    # 1. Insert seed data into v15
    conn.execute("INSERT INTO projects (id, name, repo_path, created_at) VALUES ('p1', 'test_proj', '/repo', '2026-01-01T00:00:00Z')")
    conn.execute(
        "INSERT INTO knowledge_items (id, project_id, key, title, kind, band, summary, status, depth, created_at, updated_at) "
        "VALUES ('k1', 'p1', 'webhook_queue_offloading', 'Webhook Offloading', 'component', 'intermediate', 'Summary 1', 'shaky', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO knowledge_items (id, project_id, key, title, kind, band, summary, status, depth, created_at, updated_at) "
        "VALUES ('k2', 'p1', 'maker_checker_pci_dss', 'Maker Checker', 'decision', 'advanced', 'Summary 2', 'shaky', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
    )

    # Add 2 historical explanations from the user's real DB
    conn.execute("INSERT INTO explanations (id, item_id, audience, depth, learner_text, score, self_rating, created_at) VALUES (1, 'k1', 'self', 1, 'Kafka queue offloading', 0.6, 4, '2026-11-09T07:13:17Z')")
    conn.execute("INSERT INTO explanations (id, item_id, audience, depth, learner_text, score, self_rating, created_at) VALUES (2, 'k2', 'self', 1, 'PCI-DSS dual control', 0.7, 5, '2026-11-09T07:21:59Z')")

    # Add an existing graded attempt in 015
    conn.execute(
        "INSERT INTO explain_attempts (id, project_id, item_key, item_id, question, learner_answer, confidence, status, submitted_quality, quality, score, confidence_gap, rubric_json, grader, model_name, mastery_label, created_at, graded_at) "
        "VALUES ('existing-1', 'p1', 'webhook_queue_offloading', 'k1', 'Q?', 'Answer 1', 3, 'graded', 4, 4, 0.8, -1, '{\"key_points\": [\"pt1\"]}', 'agent', 'claude-3-7-sonnet', 'agent-assessed', '2026-11-08T10:00:00Z', '2026-11-08T10:05:00Z')"
    )
    conn.commit()

    # Verify v15 schema before migration: learner_answer NOT NULL, no key_points_json
    cols_v15 = {r[1] for r in conn.execute("PRAGMA table_info(explain_attempts)").fetchall()}
    assert "key_points_json" not in cols_v15
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 15

    # 2. Run migration to 016
    migrate(conn, db_file)

    # 3. Assert version and columns
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 17
    cols_v16 = {r[1] for r in conn.execute("PRAGMA table_info(explain_attempts)").fetchall()}
    assert "key_points_json" in cols_v16

    # 4. Assert existing attempt preserved
    ex_row = conn.execute("SELECT * FROM explain_attempts WHERE id='existing-1'").fetchone()
    assert ex_row is not None
    assert ex_row["learner_answer"] == "Answer 1"
    assert ex_row["status"] == "graded"
    assert ex_row["key_points_json"] is None

    # 5. Assert backfilled legacy rows exist from explanations
    leg1 = conn.execute("SELECT * FROM explain_attempts WHERE id='legacy-1'").fetchone()
    assert leg1 is not None
    assert leg1["grader"] == "legacy"
    assert leg1["mastery_label"] == "legacy-unverified"
    assert leg1["quality"] == 3  # round(0.6 * 5)
    assert leg1["score"] == 0.6
    assert leg1["rubric_json"] is None

    leg2 = conn.execute("SELECT * FROM explain_attempts WHERE id='legacy-2'").fetchone()
    assert leg2 is not None
    assert leg2["grader"] == "legacy"
    assert leg2["mastery_label"] == "legacy-unverified"
    assert leg2["quality"] == 4  # round(0.7 * 5)
    assert leg2["score"] == 0.7

    # 6. Assert latest_defensibility_view surfaces only the verified agent graded attempt (existing-1), NOT the legacy ones
    view_rows = conn.execute("SELECT * FROM latest_defensibility_view WHERE project_id='p1'").fetchall()
    assert len(view_rows) == 1
    assert view_rows[0]["attempt_id"] == "existing-1"
    assert view_rows[0]["grader"] == "agent"

    # 7. Assert pending attempt with NULL learner_answer and key_points_json succeeds
    conn.execute(
        "INSERT INTO explain_attempts (id, project_id, item_key, item_id, question, learner_answer, key_points_json, status, created_at) "
        "VALUES ('pend-new', 'p1', 'webhook_queue_offloading', 'k1', 'New Q', NULL, '[{\"point\": \"p1\"}]', 'pending', datetime('now'))"
    )
    conn.commit()
    pend_row = conn.execute("SELECT * FROM explain_attempts WHERE id='pend-new'").fetchone()
    assert pend_row is not None
    assert pend_row["status"] == "pending"
    assert pend_row["learner_answer"] is None
    assert pend_row["key_points_json"] == '[{"point": "p1"}]'

    conn.close()


def test_schema_behind_refusal_on_v15_db(tmp_path: Path):
    """Ensure manage_knowledge and services hard refuse with actionable error on v15 DB."""
    db_file = tmp_path / "v15_refusal.db"
    conn = _setup_v15_db(db_file)

    conn.execute("INSERT INTO projects (id, name, repo_path, created_at) VALUES ('p1', 'test_proj', '/repo', '2026-01-01T00:00:00Z')")
    conn.execute(
        "INSERT INTO knowledge_items (id, project_id, key, title, kind, band, summary, status, depth, created_at, updated_at) "
        "VALUES ('k1', 'p1', 'auth_core', 'Auth', 'component', 'intermediate', 'Auth Summary', 'unexplained', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
    )
    conn.commit()

    # All explain operations must refuse because key_points_json is missing
    with pytest.raises(ValidationError, match="Schema behind: 'explain_attempts' is missing required column 'key_points_json'"):
        explanation_service.create_pending_attempt(
            conn, project_id="p1", key="auth_core", key_points=[{"point": "pt1", "ref": "a.py", "evidence": "ev"}]
        )

    with pytest.raises(ValidationError, match="Schema behind: 'explain_attempts' is missing required column 'key_points_json'"):
        explanation_service.record_answer(
            conn, project_id="p1", key="auth_core", learner_text="Answer text"
        )

    with pytest.raises(ValidationError, match="Schema behind: 'explain_attempts' is missing required column 'key_points_json'"):
        explanation_service.grade_attempt(
            conn, project_id="p1", attempt_id="some_att", rubric={"key_points": [], "covered_points": [], "missed_points": [], "evidence_notes": "notes"}
        )

    with pytest.raises(ValidationError, match="Schema behind: 'explain_attempts' is missing required column 'key_points_json'"):
        explanation_service.get_defensibility(conn, project_id="p1")

    with pytest.raises(ValidationError, match="Schema behind: 'explain_attempts' is missing required column 'key_points_json'"):
        knowledge_service.record_explanation(
            conn, project_id="p1", key="auth_core", learner_text="Legacy answer", score=0.8
        )

    conn.close()


def test_concurrent_migrations_two_processes(tmp_path: Path):
    """Test two distinct OS processes migrating simultaneously without database lock errors."""
    db_file = tmp_path / "concurrent_mig.db"
    conn = sqlite3.connect(db_file)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.close()

    script = f"""
import sys
from pathlib import Path
from learnloop.persistence.db import connect

db_path = r"{db_file}"
try:
    conn = connect(db_path)
    v = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    if v != 17:
        sys.exit(2)
    sys.exit(0)
except Exception as e:
    print(f"Error: {{e}}", file=sys.stderr)
    sys.exit(1)
"""
    p1 = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p2 = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    out1, err1 = p1.communicate(timeout=20)
    out2, err2 = p2.communicate(timeout=20)

    assert p1.returncode == 0, f"Process 1 failed with code {p1.returncode}: {err1.decode()}"
    assert p2.returncode == 0, f"Process 2 failed with code {p2.returncode}: {err2.decode()}"

    final_conn = sqlite3.connect(db_file)
    assert final_conn.execute("PRAGMA user_version").fetchone()[0] == 17
    final_conn.close()


def test_cmd_doctor_schema_detection(tmp_path: Path, monkeypatch, capsys):
    """Test learnloop doctor flags schema version and missing column on v15 DB."""
    from learnloop.cli import cmd_doctor
    from learnloop.config import Settings

    db_file = tmp_path / "doctor_test.db"
    conn = _setup_v15_db(db_file)
    conn.close()

    # Point settings to v15 database
    monkeypatch.setattr(Settings, "load", lambda: Settings(db_path=db_file))

    with patch(
        "learnloop.daemon.probe_stdio_mcp",
        return_value={"ready": True, "tools": ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]},
    ):
        # Doctor must report schema v15 and return nonzero exit code due to outdated schema
        ret = cmd_doctor(repo=tmp_path)
        assert ret != 0

        out = capsys.readouterr().out
        assert "Schema:      v15" in out
        assert "'explain_attempts' table is missing 'key_points_json' column" in out

        # Now upgrade DB to latest (v17)
        conn = connect(db_file)
        conn.close()

        ret_latest = cmd_doctor(repo=tmp_path)
        out_latest = capsys.readouterr().out
        assert "Schema:      v17" in out_latest
        assert "100% Local SQLite database healthy" in out_latest


def test_concurrent_migrations_four_processes_fresh_db(tmp_path: Path):
    """Four processes creating and migrating a brand-new DB at once must all succeed.

    Regression: version check and migration script ran in separate transactions, so a second
    process could re-run an ALTER TABLE ("duplicate column name"); and the first WAL switch on a
    new file could raise "database is locked".
    """
    script = (
        "import sys; from learnloop.persistence.db import connect; "
        "c = connect(sys.argv[1]); assert c.execute('PRAGMA user_version').fetchone()[0] == 17"
    )
    for rnd in range(3):
        db_file = tmp_path / f"fresh_{rnd}.db"
        procs = [
            subprocess.Popen([sys.executable, "-c", script, str(db_file)], stderr=subprocess.PIPE)
            for _ in range(4)
        ]
        for p in procs:
            _, err = p.communicate(timeout=60)
            assert p.returncode == 0, err.decode()
