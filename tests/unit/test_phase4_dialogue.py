"""Unit tests for Phase 4: Dialogue plane, FastMCP resources, explain-back guardrails, and defensibility."""

import json
from pathlib import Path
import pytest
from starlette.testclient import TestClient

from learnloop.config import Settings
from learnloop.domain.errors import ValidationError
from learnloop.http_server import create_app
from learnloop.mcp.tools.cluster import resolve_project_id
from learnloop.persistence.db import connect
from learnloop.server import build_server
from learnloop.services import capture_service, explanation_service, knowledge_service


@pytest.fixture
def test_setup(tmp_path: Path):
    db_path = tmp_path / "test.db"
    conn = connect(db_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "main.py").write_text("print('hello')\n")

    proj = capture_service.start_project(conn, "dialogue_test", str(repo))
    pid = proj["id"]

    # Register known commit and path
    conn.execute(
        "INSERT INTO commits (sha, project_id, message, files, committed_at, kind) "
        "VALUES ('c111', ?, 'initial', '[\"main.py\"]', '2026-01-01T00:00:00Z', 'commit')",
        (pid,),
    )
    conn.commit()

    # Register sample knowledge items
    knowledge_service.register_knowledge_item(
        conn,
        project_id=pid,
        key="comp_auth",
        title="Authentication Gateway",
        kind="component",
        band="intermediate",
        files=["main.py"],
        summary="Token authentication gateway",
    )

    settings = Settings(db_path=db_path)
    server = build_server(settings)
    yield conn, settings, pid, repo, server
    conn.close()


def test_migration_015_schema(test_setup):
    """Verify migration 015 creates explain_attempts and latest_defensibility_view."""
    conn, settings, pid, repo, server = test_setup

    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='explain_attempts'"
    ).fetchone()
    assert row is not None

    row_v = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='view' AND name='latest_defensibility_view'"
    ).fetchone()
    assert row_v is not None


def test_explain_guardrails_answer_first_required(test_setup):
    """Guardrail: Reject grade submitted without a stored answer."""
    conn, settings, pid, repo, server = test_setup

    rubric = {
        "key_points": ["Token validation", "Session timeout"],
        "covered_points": ["Token validation"],
        "missed_points": ["Session timeout"],
        "evidence_notes": "Learner mentioned tokens but not timeouts.",
        "ref": "main.py",
    }

    # Attempting to grade without recording an answer first must fail
    with pytest.raises(ValidationError, match="no stored answer found"):
        explanation_service.grade_attempt(
            conn,
            project_id=pid,
            key="comp_auth",
            rubric=rubric,
            quality=3,
        )


def test_ground_truth_in_code_ref_required(test_setup):
    """Ground truth in code: Each rubric point must carry evidence and a valid ref from item's tracked files."""
    conn, settings, pid, repo, server = test_setup

    fixed_points = [
        {"point": "Token check", "ref": "main.py"},
        {"point": "Session validation", "ref": "main.py"},
    ]

    ans = explanation_service.record_answer(
        conn,
        project_id=pid,
        key="comp_auth",
        learner_text="Checks auth tokens in main.py.",
        confidence=4,
        key_points=fixed_points,
    )

    # 1. Missing ref entirely -> rejected
    with pytest.raises(ValidationError, match="missing file path or commit ref"):
        explanation_service.grade_attempt(
            conn,
            project_id=pid,
            attempt_id=ans["attempt_id"],
            rubric={
                "key_points": ["Token check", "Session validation"],
                "covered_points": ["Token check", "Session validation"],
                "missed_points": [],
                "evidence_notes": "Valid evidence exceeding minimum length requirement.",
                # No ref!
            },
            quality=4,
        )

    # 2. Invalid ref (not in item's files or baseline commit) -> rejected
    with pytest.raises(ValidationError, match="not a valid tracked file or baseline commit"):
        explanation_service.grade_attempt(
            conn,
            project_id=pid,
            attempt_id=ans["attempt_id"],
            rubric={
                "key_points": ["Token check", "Session validation"],
                "covered_points": ["Token check", "Session validation"],
                "missed_points": [],
                "evidence_notes": "Valid evidence exceeding minimum length requirement.",
                "ref": "unknown_file.py",
            },
            quality=4,
        )

    # 3. Minimum evidence length (< 15 chars) -> rejected
    with pytest.raises(ValidationError, match="too short"):
        explanation_service.grade_attempt(
            conn,
            project_id=pid,
            attempt_id=ans["attempt_id"],
            rubric={
                "key_points": ["Token check", "Session validation"],
                "covered_points": ["Token check", "Session validation"],
                "missed_points": [],
                "evidence_notes": "short note",
                "ref": "main.py",
            },
            quality=4,
        )

    # 4. Adding/removing/rewriting points at grading time -> rejected
    with pytest.raises(ValidationError, match="cannot add, remove, or rewrite key points"):
        explanation_service.grade_attempt(
            conn,
            project_id=pid,
            attempt_id=ans["attempt_id"],
            rubric={
                "key_points": ["Token check", "Tampered point"],
                "covered_points": ["Token check"],
                "missed_points": ["Tampered point"],
                "evidence_notes": "Valid evidence exceeding minimum length requirement.",
                "ref": "main.py",
            },
            quality=3,
        )

    # 5. Valid ref ("main.py") and matching points -> accepted
    res = explanation_service.grade_attempt(
        conn,
        project_id=pid,
        attempt_id=ans["attempt_id"],
        rubric={
            "key_points": ["Token check", "Session validation"],
            "covered_points": ["Token check", "Session validation"],
            "missed_points": [],
            "evidence_notes": "Verified in main.py line 1 to line 20.",
            "ref": "main.py",
        },
        quality=4,
        model_name="claude-3-7-sonnet",
    )
    assert res["status"] == "graded"


def test_baseline_commit_only_fails_and_point_scaling(test_setup):
    """Citing only baseline commit on every point fails; scaling based on file count enforced."""
    conn, settings, pid, repo, server = test_setup

    # Register commit for auth.py so it's a known project path
    conn.execute(
        "INSERT INTO commits (sha, project_id, message, files, committed_at, kind) "
        "VALUES ('c222', ?, 'add auth', '[\"auth.py\"]', '2026-01-01T01:00:00Z', 'commit')",
        (pid,),
    )
    conn.commit()

    # Register item with 2 files -> requires min 3 points
    knowledge_service.register_knowledge_item(
        conn,
        project_id=pid,
        key="comp_two_files",
        title="Two Files Component",
        kind="component",
        band="intermediate",
        files=["main.py", "auth.py"],
        summary="A two file component",
    )

    # Calling record_answer with only 2 points for a 2-file item fails validation
    with pytest.raises(ValidationError, match="requires at least 3 key points"):
        explanation_service.record_answer(
            conn,
            project_id=pid,
            key="comp_two_files",
            learner_text="Explaining two files.",
            confidence=4,
            key_points=[
                {"point": "Point 1", "ref": "main.py"},
                {"point": "Point 2", "ref": "auth.py"},
            ],
        )

    # Calling with only baseline commit across all points fails
    base_commit = "c0ffee1"
    conn.execute("UPDATE knowledge_items SET baseline_commit=? WHERE key='comp_two_files'", (base_commit,))
    conn.commit()

    with pytest.raises(ValidationError, match="Citing only the baseline commit"):
        explanation_service.record_answer(
            conn,
            project_id=pid,
            key="comp_two_files",
            learner_text="Explaining two files.",
            confidence=4,
            key_points=[
                {"point": "Point 1", "ref": base_commit},
                {"point": "Point 2", "ref": base_commit},
                {"point": "Point 3", "ref": base_commit},
            ],
        )


def test_quality_ceiling_computation_and_clamping(test_setup):
    """Quality ceiling: compute ceiling from covered/missed/wrong counts and clamp agent's submitted quality."""
    conn, settings, pid, repo, server = test_setup

    points = [
        {"point": "Point 1", "ref": "main.py"},
        {"point": "Point 2", "ref": "main.py"},
        {"point": "Point 3", "ref": "main.py"},
        {"point": "Point 4", "ref": "main.py"},
        {"point": "Point 5", "ref": "main.py"},
    ]

    ans = explanation_service.record_answer(
        conn,
        project_id=pid,
        key="comp_auth",
        learner_text="Token checking is present but I don't know about session expiry.",
        confidence=5,
        key_points=points,
    )

    # Agent leniently submits quality=5, but 1 of 5 points was missed -> ceiling is 4!
    grade_res = explanation_service.grade_attempt(
        conn,
        project_id=pid,
        attempt_id=ans["attempt_id"],
        rubric={
            "key_points": ["Point 1", "Point 2", "Point 3", "Point 4", "Point 5"],
            "covered_points": ["Point 1", "Point 2", "Point 3", "Point 4"],
            "missed_points": ["Point 5"],
            "evidence_notes": "Checked token check in main.py carefully.",
            "ref": "main.py",
        },
        quality=5,  # Submitted quality 5
        model_name="claude-3-7-sonnet",
    )

    # Submitted quality was 5, effective quality clamped to 4 (ceiling <= 4 when points missed)
    assert grade_res["submitted_quality"] == 5
    assert grade_res["quality"] == 4
    assert grade_res["effective_quality"] == 4
    assert grade_res["rubric_ceiling"] == 4

    # Both submitted and effective quality stored in DB
    db_row = conn.execute(
        "SELECT submitted_quality, quality, grader, model_name FROM explain_attempts WHERE id=?",
        (ans["attempt_id"],),
    ).fetchone()
    assert db_row["submitted_quality"] == 5
    assert db_row["quality"] == 4
    assert "(self-reported)" in db_row["model_name"]


def test_legacy_explain_excluded_from_defensibility(test_setup):
    """Legacy explain loophole: explain with no prior answer and no rubric must not raise defensibility."""
    conn, settings, pid, repo, server = test_setup

    # Register another item
    knowledge_service.register_knowledge_item(
        conn,
        project_id=pid,
        key="legacy_comp",
        title="Legacy Component",
        kind="component",
        band="basic",
        files=["main.py"],
        summary="A legacy item",
    )

    # Record direct legacy explanation (no answer-first, no rubric)
    exp = knowledge_service.record_explanation(
        conn,
        project_id=pid,
        key="legacy_comp",
        learner_text="Legacy plain text explanation.",
        score=0.9,
    )
    assert exp["status"] == "explained"

    # Verify explain_attempts row was stored as legacy
    legacy_row = conn.execute(
        "SELECT * FROM explain_attempts WHERE project_id=? AND item_key='legacy_comp'",
        (pid,),
    ).fetchone()
    assert legacy_row is not None
    assert legacy_row["grader"] == "legacy"
    assert legacy_row["rubric_json"] is None

    # Defensibility view MUST BE EMPTY for this legacy item
    defensibility_records = explanation_service.get_defensibility(conn, project_id=pid, key="legacy_comp")
    assert len(defensibility_records) == 0


def test_ambiguous_project_resolution_error(tmp_path: Path):
    """Resources & cluster: when multiple projects exist and cwd does not match, raise clear error."""
    db_path = tmp_path / "multi_proj.db"
    conn = connect(db_path)

    p1_dir = tmp_path / "p1_dir"
    p1_dir.mkdir()
    p2_dir = tmp_path / "p2_dir"
    p2_dir.mkdir()
    other_dir = tmp_path / "somewhere_else"
    other_dir.mkdir()

    capture_service.start_project(conn, "P1", str(p1_dir))
    capture_service.start_project(conn, "P2", str(p2_dir))

    import os
    orig_cwd = os.getcwd()
    try:
        os.chdir(str(other_dir))
        with pytest.raises(ValueError, match="Ambiguous project resolution"):
            resolve_project_id(conn)
    finally:
        os.chdir(orig_cwd)
        conn.close()


def test_fastmcp_resources_registration(test_setup):
    """Verify read-only FastMCP resources (both current and explicit {project_id}) work with daemon down."""
    conn, settings, pid, repo, server = test_setup

    registered_uris = {str(r.uri) for r in server._resource_manager.list_resources()}
    assert {
        "learnloop://project/current/briefing",
        "learnloop://project/current/due",
        "learnloop://project/current/knowledge",
        "learnloop://project/current/concepts",
        "learnloop://project/current/queue",
    } <= registered_uris

    # Read each resource directly
    briefing_content = server._resource_manager._resources["learnloop://project/current/briefing"].fn()
    assert isinstance(briefing_content, str)
    assert pid in briefing_content

    due_content = json.loads(server._resource_manager._resources["learnloop://project/current/due"].fn())
    assert due_content["project_id"] == pid
    assert "fallback" in due_content

    knowledge_content = json.loads(server._resource_manager._resources["learnloop://project/current/knowledge"].fn())
    assert knowledge_content["project_id"] == pid
    assert "fallback" in knowledge_content

    concepts_content = server._resource_manager._resources["learnloop://project/current/concepts"].fn()
    assert "Concepts" in concepts_content
    assert pid in concepts_content

    queue_content = json.loads(server._resource_manager._resources["learnloop://project/current/queue"].fn())
    assert queue_content["project_id"] == pid
    assert "pending_count" in queue_content
    assert "fallback" in queue_content


@pytest.mark.asyncio
async def test_streamable_http_resources_read(test_setup):
    """Test listing and reading FastMCP resources over Streamable HTTP (/mcp)."""
    import httpx
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from learnloop.http_server import create_app, lifespan

    conn, settings, pid, repo, server = test_setup
    test_app = create_app(settings=settings)

    async with lifespan(test_app):
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as http_client:
            async with streamable_http_client(
                url="http://127.0.0.1:8765/mcp",
                http_client=http_client,
            ) as (read_stream, write_stream, get_session_id):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()

                    # 1. List resources over Streamable HTTP
                    resources_res = await session.list_resources()
                    uris = {str(r.uri) for r in resources_res.resources}
                    assert "learnloop://project/current/briefing" in uris
                    assert "learnloop://project/current/knowledge" in uris
                    assert "learnloop://project/current/due" in uris

                    # 2. Read explicit project resource over Streamable HTTP
                    read_res = await session.read_resource(f"learnloop://project/{pid}/knowledge")
                    assert len(read_res.contents) >= 1
                    assert "comp_auth" in read_res.contents[0].text

                    # 3. Read current briefing resource over Streamable HTTP
                    briefing_res = await session.read_resource("learnloop://project/current/briefing")
                    assert len(briefing_res.contents) >= 1
                    assert "LearnLoop Session Briefing" in briefing_res.contents[0].text
