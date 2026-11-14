"""End-to-end tests for Streamable HTTP MCP transport, session management, and DNS rebinding protection."""

import pytest
import httpx
from starlette.testclient import TestClient
from mcp.client.streamable_http import streamable_http_client
from mcp.client.session import ClientSession

from learnloop.http_server import app, create_app, lifespan


@pytest.mark.asyncio
async def test_streamable_http_client_session_tools_and_prompts():
    """Connect with real MCP ClientSession over Streamable HTTP and assert non-empty tools & prompts with session ID."""
    test_app = create_app()
    async with lifespan(test_app):
        transport = httpx.ASGITransport(app=test_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as http_client:
            async with streamable_http_client(
                url="http://127.0.0.1:8765/mcp",
                http_client=http_client,
            ) as (read_stream, write_stream, get_session_id):
                async with ClientSession(read_stream, write_stream) as session:
                    init_res = await session.initialize()
                    assert init_res.serverInfo.name == "learnloop"

                    # Assert valid Mcp-Session-Id
                    session_id = get_session_id()
                    assert session_id is not None
                    assert len(session_id) >= 16

                    # Assert tools list non-empty (all 4 clustered tools present)
                    tools_res = await session.list_tools()
                    tool_names = {t.name for t in tools_res.tools}
                    assert len(tools_res.tools) == 4
                    assert {
                        "track_intent",
                        "manage_reviews",
                        "manage_knowledge",
                        "explore_project",
                    } == tool_names

                    # Assert prompts list non-empty
                    prompts_res = await session.list_prompts()
                    prompt_names = {p.name for p in prompts_res.prompts}
                    assert len(prompts_res.prompts) >= 5
                    assert {
                        "tour",
                        "catch-up",
                        "review",
                        "interview",
                        "did-you-know",
                    } <= prompt_names


def test_dns_rebinding_protection_rejects_unauthorized_host():
    """Transport security must reject requests bearing unauthorized Host headers."""
    with TestClient(create_app(), base_url="http://127.0.0.1:8765") as client:
        # Valid loopback Host header succeeds
        r_valid = client.get("/health", headers={"Host": "127.0.0.1:8765"})
        assert r_valid.status_code == 200

        # Malicious external Host header is blocked by DNS rebinding protection (RFC 421 Misdirected Request)
        r_evil = client.post(
            "/mcp/",
            headers={"Host": "attacker.evil.com", "Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": "1", "method": "initialize", "params": {}},
        )
        assert r_evil.status_code == 421
        assert "Invalid Host header" in r_evil.text


def test_whole_app_origin_validation_rejects_evil_origin():
    """Whole-app middleware must reject unauthorized Origin headers across all endpoints with 403."""
    with TestClient(create_app(), base_url="http://127.0.0.1:8765") as client:
        # 1. POST /api/record-commit with evil origin must return 403
        r_commit = client.post(
            "/api/record-commit",
            headers={"Origin": "https://evil.example"},
            json={"sha": "abc1234567890", "message": "evil commit"},
        )
        assert r_commit.status_code == 403
        assert "Invalid Origin header" in r_commit.text

        # 2. GET /health with evil origin must return 403
        r_health = client.get("/health", headers={"Origin": "https://evil.example"})
        assert r_health.status_code == 403

        # 3. Valid local origin succeeds
        r_ok = client.get("/health", headers={"Origin": "http://127.0.0.1:8765"})
        assert r_ok.status_code == 200

        # 4. Request with NO Origin header (hook/CLI/curl) succeeds through middleware
        r_no_origin = client.get("/health")
        assert r_no_origin.status_code == 200


def test_post_mcp_and_post_mcp_slash_without_redirect():
    """Both POST /mcp and POST /mcp/ must work directly without any 307/308 redirect."""
    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "1.0"},
        },
    }
    headers = {
        "Host": "127.0.0.1:8765",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    with TestClient(create_app(), base_url="http://127.0.0.1:8765") as client:
        # 1. POST /mcp (without trailing slash) - must NOT redirect
        r_no_slash = client.post("/mcp", headers=headers, json=init_payload, follow_redirects=False)
        assert r_no_slash.status_code == 200, f"Expected 200 but got {r_no_slash.status_code}"
        assert r_no_slash.headers.get("location") is None
        assert "learnloop" in r_no_slash.text

        # 2. POST /mcp/ (with trailing slash) - must also succeed directly
        r_slash = client.post("/mcp/", headers=headers, json=init_payload, follow_redirects=False)
        assert r_slash.status_code == 200, f"Expected 200 but got {r_slash.status_code}"
        assert r_slash.headers.get("location") is None
        assert "learnloop" in r_slash.text


def test_create_app_fresh_instances_run_repeatedly():
    """create_app creates completely isolated instances without private SDK attribute mutation."""
    from learnloop.http_server import create_app

    app1 = create_app()
    with TestClient(app1, base_url="http://127.0.0.1:8765") as c1:
        r1 = c1.get("/health")
        assert r1.status_code == 200

    app2 = create_app()
    with TestClient(app2, base_url="http://127.0.0.1:8765") as c2:
        r2 = c2.get("/health")
        assert r2.status_code == 200
