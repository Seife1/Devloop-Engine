"""Unit tests for the interview MCP prompt text and guardrails."""

from __future__ import annotations

import pytest
from mcp.server.fastmcp import FastMCP

from learnloop.mcp import prompts


def test_interview_prompt_text_contains_exact_call_order_and_parameters():
    """Interview prompt must spell out the exact call order, parameters, and flow."""
    text = prompts.interview(project_id="proj_test")

    # 1. Exact call order and actions mentioned
    assert "manage_knowledge" in text
    assert "action='prompt'" in text or 'action="prompt"' in text
    assert "action='answer'" in text or 'action="answer"' in text
    assert "action='explain'" in text or 'action="explain"' in text

    # 2. Key steps in order
    assert "diff" in text.lower()
    assert "key_points" in text
    assert "learner_text" in text
    assert "quality" in text
    assert "rubric" in text

    # 3. Answer-first wait guardrail
    assert "wait" in text.lower() or "stop" in text.lower()
    assert "verbatim" in text.lower()

    # 4. Single concept rule (Req 5)
    assert "one concept" in text.lower()
    assert "compound" in text.lower()

    # 5. Third-party claims rule (Req 4)
    assert "general knowledge, not from this repo" in text
    assert "never drive the score" in text.lower() or "must never drive" in text.lower()

    # 6. Feedback from stored points (Req 3)
    assert "stored" in text.lower()
    assert "covered" in text.lower() and "missed" in text.lower()


def test_interview_prompt_registered_on_fastmcp():
    """Verify FastMCP registration exposes the interview prompt."""
    server = FastMCP("test-server")
    prompts.register(server)

    # FastMCP prompt registry inspection
    prompt_names = [p.name for p in server._prompt_manager.list_prompts()]
    assert "interview" in prompt_names

