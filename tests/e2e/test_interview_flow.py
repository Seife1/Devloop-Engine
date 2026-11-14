"""End-to-End test for the streamlined explain-back & interview flow.

Simulates the exact correct call sequence with the fewest calls and counts them,
verifying that stored points drive feedback without trial-and-error retries.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from learnloop.config import Settings
from learnloop.persistence.db import connect
from learnloop.server import build_server
from learnloop.services import capture_service, knowledge_service


class CallCountingServer:
    """Wrapper around FastMCP server to count tool calls during the interview."""

    def __init__(self, server):
        self.server = server
        self.call_history: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, args: dict):
        self.call_history.append((name, args))
        result = await self.server.call_tool(name, args)
        content = result[0] if isinstance(result, tuple) else result
        return json.loads(content[0].text)

    @property
    def call_count(self) -> int:
        return len(self.call_history)


@pytest.fixture
def interview_env(tmp_path: Path):
    """Set up git repo, commits, knowledge item, and MCP server."""
    db_path = tmp_path / "interview_test.db"
    conn = connect(db_path)
    repo = tmp_path / "interview_repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    auth_file = repo / "auth.py"
    auth_file.write_text(
        "def verify_token(token, secret):\n"
        "    # verifies signature and exp claim\n"
        "    return True\n",
        encoding="utf-8",
    )

    proj = capture_service.start_project(conn, "interview_test", str(repo))
    pid = proj["id"]

    # Register commit touching auth.py
    conn.execute(
        "INSERT INTO commits (sha, project_id, message, files, committed_at, kind) "
        "VALUES ('a1b2c3d', ?, 'feat: add auth token validation', '[\"auth.py\"]', '2026-01-01T00:00:00Z', 'commit')",
        (pid,),
    )
    conn.commit()

    # Register knowledge item
    item = knowledge_service.register_knowledge_item(
        conn,
        project_id=pid,
        key="comp_auth",
        title="Token Authentication Service",
        kind="component",
        band="intermediate",
        files=["auth.py"],
        summary="Verifies HMAC signatures and expiration claims for bearer tokens.",
    )
    from learnloop.services.review_service import _ensure_review_schedule
    _ensure_review_schedule(conn, item["id"])
    conn.execute("UPDATE item_reviews SET due_at='2020-01-01T00:00:00Z' WHERE item_id=?", (item["id"],))
    conn.commit()
    conn.close()

    settings = Settings(db_path=db_path)
    server = build_server(settings)
    counting_server = CallCountingServer(server)

    return counting_server, pid, repo


@pytest.mark.asyncio
async def test_interview_flow_fewest_calls_and_stored_points(interview_env):
    """Simulate the streamlined interview sequence and verify exact minimal call count."""
    server, pid, repo = interview_env

    # Step 1: Select Topic & Review Diff (Call 1)
    due_res = await server.call_tool(
        "manage_reviews",
        {"action": "due", "project_id": pid, "limit": 1},
    )
    assert len(due_res["items"]) >= 1
    item_key = due_res["items"][0]["key"]
    assert item_key == "comp_auth"
    assert server.call_count == 1

    # Step 2: Fix Rubric Key Points Before Asking Learner (Call 2)
    # The agent derives key points from the diff and fixes them with action='prompt'
    prompt_res = await server.call_tool(
        "manage_knowledge",
        {
            "action": "prompt",
            "project_id": pid,
            "key": item_key,
            "question": "How does the token validator verify signatures?",
            "key_points": [
                {
                    "point": "HMAC signature verification",
                    "ref": "auth.py",
                    "evidence": "Verifies cryptographic signature against shared secret in auth.py",
                },
                {
                    "point": "Expiration claim validation",
                    "ref": "auth.py",
                    "evidence": "Checks exp claim against current timestamp in auth.py",
                },
            ],
        },
    )
    assert prompt_res["status"] == "pending"
    attempt_id = prompt_res["attempt_id"]
    assert attempt_id.startswith("exp_")
    assert prompt_res["key_points"] == ["HMAC signature verification", "Expiration claim validation"]
    assert server.call_count == 2

    # Step 3: Agent asks question in chat and STOPS/WAITS (0 tool calls)
    # Learner replies: "It verifies the cryptographic HMAC signature against the secret."

    # Step 4: Record Learner's Answer Verbatim (Call 3)
    answer_res = await server.call_tool(
        "manage_knowledge",
        {
            "action": "answer",
            "project_id": pid,
            "key": item_key,
            "attempt_id": attempt_id,
            "learner_text": "It verifies the cryptographic HMAC signature against the secret.",
            "confidence": 4,
        },
    )
    assert answer_res["status"] == "pending"
    assert answer_res["attempt_id"] == attempt_id
    assert server.call_count == 3

    # Step 5: Grade Each Stored Point Against Code Evidence (Call 4)
    # Evaluates against the EXACT stored points established in Step 2
    grade_res = await server.call_tool(
        "manage_knowledge",
        {
            "action": "explain",
            "project_id": pid,
            "key": item_key,
            "attempt_id": attempt_id,
            "quality": 3,
            "rubric": {
                "key_points": ["HMAC signature verification", "Expiration claim validation"],
                "covered_points": ["HMAC signature verification"],
                "missed_points": ["Expiration claim validation"],
                "evidence_notes": (
                    "Learner correctly explained HMAC signature verification in auth.py "
                    "but omitted expiration timestamp checks."
                ),
                "ref": "auth.py",
            },
        },
    )

    # Assert exact minimal call count: exactly 4 calls from start to finish
    assert server.call_count == 4

    # Assert successful grading
    assert grade_res["status"] == "graded"
    assert grade_res["effective_quality"] == 2
    assert grade_res["score"] == 0.4

    # Verify that stored points drive feedback (Requirement 3)
    assert grade_res["stored_points"] == ["HMAC signature verification", "Expiration claim validation"]
    assert grade_res["covered_stored_points"] == ["HMAC signature verification"]
    assert grade_res["missed_stored_points"] == ["Expiration claim validation"]
    assert grade_res["stored_points_summary"]["covered_count"] == 1
    assert grade_res["stored_points_summary"]["missed_count"] == 1
    assert "Covered (1/2)" in grade_res["feedback_guidance"]
    assert "Missed (1/2)" in grade_res["feedback_guidance"]


@pytest.mark.asyncio
async def test_interview_direct_3_calls_when_item_already_known(interview_env):
    """When the knowledge item is already known from session context, flow takes exactly 3 calls."""
    server, pid, repo = interview_env

    # 1. Prompt (fixes rubric points before asking)
    p_res = await server.call_tool(
        "manage_knowledge",
        {
            "action": "prompt",
            "project_id": pid,
            "key": "comp_auth",
            "question": "What is the token validation procedure?",
            "key_points": [
                {"point": "Signature check", "ref": "auth.py", "evidence": "HMAC signature check"},
                {"point": "Timestamp check", "ref": "auth.py", "evidence": "Expiration time check"},
            ],
        },
    )
    att_id = p_res["attempt_id"]

    # 2. Answer (records learner text)
    await server.call_tool(
        "manage_knowledge",
        {
            "action": "answer",
            "project_id": pid,
            "key": "comp_auth",
            "attempt_id": att_id,
            "learner_text": "Checks signature and timestamp.",
            "confidence": 5,
        },
    )

    # 3. Explain (grades against stored points)
    g_res = await server.call_tool(
        "manage_knowledge",
        {
            "action": "explain",
            "project_id": pid,
            "key": "comp_auth",
            "attempt_id": att_id,
            "quality": 5,
            "rubric": {
                "key_points": ["Signature check", "Timestamp check"],
                "covered_points": ["Signature check", "Timestamp check"],
                "missed_points": [],
                "evidence_notes": "Both signature and timestamp validation verified in auth.py logic.",
                "ref": "auth.py",
            },
        },
    )

    # Total calls is strictly 3
    assert server.call_count == 3
    assert g_res["status"] == "graded"
    assert g_res["effective_quality"] == 5
    assert g_res["covered_stored_points"] == ["Signature check", "Timestamp check"]
    assert g_res["missed_stored_points"] == []
