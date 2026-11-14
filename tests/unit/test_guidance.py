"""Unit tests for LearnLoop canonical agent guidance and discovery."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from learnloop.config import Settings
from learnloop.mcp.guidance import (
    GUIDANCE_LAST_UPDATED,
    GUIDANCE_RESOURCE_URI,
    GUIDANCE_VERSION,
    get_canonical_guidance_markdown,
)
from learnloop.server import build_server


async def call(server, name, args):
    result = await server.call_tool(name, args)
    if isinstance(result, tuple) and len(result) > 1 and isinstance(result[1], dict):
        return result[1]
    content = result[0] if isinstance(result, tuple) else result
    return json.loads(content[0].text)


@pytest.fixture
def test_env(tmp_path: Path):
    db_path = tmp_path / "test.db"
    settings = Settings(db_path=db_path)
    server = build_server(settings)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "main.py").write_text("print('hello')\n")
    return server, settings, repo


def test_guidance_markdown_content():
    """Canonical guidance markdown contains version, last-updated, and core invariants."""
    md = get_canonical_guidance_markdown()
    assert GUIDANCE_VERSION in md
    assert GUIDANCE_LAST_UPDATED in md
    assert GUIDANCE_RESOURCE_URI in md
    assert "Rule Precedence & Authority Hierarchy" in md
    assert "Core Verification Invariants (Highest Authority)" in md
    assert "Workflow A: Session Startup & Briefing" in md
    assert "Workflow D: Defensibility Explain-Back" in md


@pytest.mark.asyncio
async def test_guidance_resources_registered(test_env):
    """FastMCP exposes learnloop://instructions/current and versioned template."""
    server, settings, repo = test_env
    resources = await server.list_resources()
    resource_uris = {str(r.uri) for r in resources}
    assert "learnloop://instructions/current" in resource_uris

    # Read the current guidance resource
    content = await server.read_resource("learnloop://instructions/current")
    assert content is not None
    item = content[0] if isinstance(content, list) else content
    text = getattr(item, "content", getattr(item, "text", str(item)))
    assert GUIDANCE_VERSION in text
    assert "Rule Precedence" in text

    # Read the versioned guidance resource
    v_content = await server.read_resource(f"learnloop://instructions/{GUIDANCE_VERSION}")
    assert v_content is not None
    v_item = v_content[0] if isinstance(v_content, list) else v_content
    v_text = getattr(v_item, "content", getattr(v_item, "text", str(v_item)))
    assert GUIDANCE_VERSION in v_text


@pytest.mark.asyncio
async def test_explore_project_guidance_action(test_env):
    """explore_project(action='guidance') returns verified discovery payload."""
    server, settings, repo = test_env

    # 1. Register project
    await call(
        server,
        "track_intent",
        {"action": "init_project", "name": "guidance_test", "repo_path": str(repo.resolve())},
    )

    # 2. Call explore_project with guidance
    res = await call(server, "explore_project", {"action": "guidance"})
    assert res is not None

    # Verify structured discovery payload
    assert "active_project" in res
    assert res["active_project"]["name"] == "guidance_test"
    assert "capabilities" in res
    assert "track_intent" in res["capabilities"]["dispatchers"]
    assert "manage_knowledge" in res["capabilities"]["dispatchers"]
    assert "learnloop://instructions/current" in res["capabilities"]["resources"]

    assert "guidance" in res
    assert res["guidance"]["version"] == GUIDANCE_VERSION
    assert res["guidance"]["last_updated"] == GUIDANCE_LAST_UPDATED
    assert res["guidance"]["source"] == GUIDANCE_RESOURCE_URI
    assert len(res["guidance"]["rule_precedence"]) >= 3
    assert "session_start" in res["guidance"]["workflows"]
    assert "explain_back" in res["guidance"]["workflows"]


@pytest.mark.asyncio
async def test_startup_payloads_surface_guidance(test_env):
    """Session startup, init, and briefing payloads include explicit guidance pointers."""
    server, settings, repo = test_env

    # 1. init_project includes guidance
    res_init = await call(
        server,
        "track_intent",
        {"action": "init_project", "name": "startup_test", "repo_path": str(repo.resolve())},
    )
    assert "guidance" in res_init
    assert res_init["guidance"]["resource_uri"] == "learnloop://instructions/current"
    assert res_init["guidance"]["action"] == "explore_project(action='guidance')"

    # 2. start_session includes guidance
    res_start = await call(
        server,
        "track_intent",
        {"action": "start_session", "summary": "Initial setup work", "files": ["main.py"]},
    )
    assert "guidance" in res_start
    assert res_start["guidance"]["resource_uri"] == "learnloop://instructions/current"

    # 3. briefing includes guidance
    res_briefing = await call(server, "manage_reviews", {"action": "briefing"})
    assert "guidance" in res_briefing
    assert res_briefing["guidance"]["resource_uri"] == "learnloop://instructions/current"


@pytest.mark.asyncio
async def test_tool_docstrings_summarize_workflows_and_link_guide(test_env):
    """Clustered tool docstrings summarize workflows and cite authoritative resource."""
    server, settings, repo = test_env
    tools = await server.list_tools()
    tool_map = {t.name: t for t in tools}

    for name in ["track_intent", "manage_reviews", "manage_knowledge", "explore_project"]:
        tool = tool_map[name]
        assert tool.description is not None
        assert "learnloop://instructions/current" in tool.description
        assert "Workflows:" in tool.description
