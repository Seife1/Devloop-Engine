"""Drive the real FastMCP server the way an IDE agent would."""

import json
import subprocess
from pathlib import Path

from learnloop.server import build_server


async def call(server, name, args):
    result = await server.call_tool(name, args)
    content = result[0] if isinstance(result, tuple) else result
    return json.loads(content[0].text)


async def test_tools_are_registered(settings):
    """The 4 domain-clustered dispatchers must be registered."""
    names = {t.name for t in await build_server(settings).list_tools()}
    assert {
        "track_intent",
        "manage_reviews",
        "manage_knowledge",
        "explore_project",
    } == names


async def test_prompts_are_registered(settings):
    """The 5 canonical learning prompts must be registered."""
    prompts = {p.name for p in await build_server(settings).list_prompts()}
    assert {
        "tour",
        "catch-up",
        "review",
        "interview",
        "did-you-know",
    } <= prompts


async def test_full_active_coding_and_reconcile_loop(settings, tmp_path: Path):
    """Simulate complete agent pair-programming loop: intent -> commit -> hook -> reconcile -> knowledge."""
    repo = tmp_path / "repo"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    run("config", "user.email", "developer@example.com")
    run("config", "user.name", "Developer")

    server = build_server(settings)

    # 1. Initialize project
    proj_res = await call(server, "track_intent", {
        "action": "init_project",
        "name": "demo-app",
        "repo_path": str(repo),
    })
    assert proj_res["created"] is True
    project_id = proj_res["id"]

    # 2. Start session / intent
    session_res = await call(server, "track_intent", {
        "action": "start_session",
        "project_id": project_id,
        "summary": "Implement repository authentication middleware",
        "rationale": "Protect sensitive API endpoints from unauthenticated callers",
        "files": ["src/auth.py"],
    })
    assert session_res["created"] is True
    assert session_res["intent_id"] is not None

    # 3. Log an architectural decision
    dec_res = await call(server, "track_intent", {
        "action": "log_decision",
        "project_id": project_id,
        "choice": "JWT with HMAC-SHA256 signature",
        "alternatives": ["Opaque database session tokens", "Asymmetric RSA keys"],
        "tradeoffs": "Stateless verification without DB lookups at the cost of token revocation complexity",
    })
    assert "decision_id" in dec_res

    # 4. Author code and commit via git
    (repo / "src").mkdir()
    (repo / "src" / "auth.py").write_text("def verify_token(tok): return True\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-qm", "feat: jwt signature verification")

    # 5. Execute git post-commit hook
    from learnloop.cli import cmd_record_commit
    assert cmd_record_commit(repo) == 0

    # 6. Reconcile commits
    reconcile_res = await call(server, "track_intent", {
        "action": "reconcile",
        "project_id": project_id,
    })
    assert "ingested" in reconcile_res and "commits_verified" in reconcile_res

    # 7. Register a grounded knowledge item (files now verified in git)
    know_res = await call(server, "manage_knowledge", {
        "action": "register",
        "project_id": project_id,
        "key": "auth.jwt_validation",
        "title": "JWT Signature Verification",
        "summary": "Validates cryptographic signatures and expiry before granting route access.",
        "kind": "concept",
        "band": "intermediate",
        "files": ["src/auth.py"],
    })
    assert "id" in know_res or "key" in know_res


async def test_hook_never_fails_outside_a_repo(tmp_path: Path):
    """cmd_record_commit gracefully returns 0 even outside a git repository."""
    from learnloop.cli import cmd_record_commit
    assert cmd_record_commit(tmp_path) == 0


async def test_manage_reviews_briefing(settings, tmp_path: Path):
    """manage_reviews briefing action returns structured session briefing."""
    server = build_server(settings)
    repo = tmp_path / "briefing-repo"
    repo.mkdir()

    proj = await call(server, "track_intent", {
        "action": "init_project",
        "name": "briefing-project",
        "repo_path": str(repo),
    })

    briefing = await call(server, "manage_reviews", {
        "action": "briefing",
        "project_id": proj["id"],
    })
    assert "due" in briefing
    assert "suggested_next" in briefing


async def test_explore_project_tour_and_technologies(settings, tmp_path: Path):
    """explore_project returns structured codebase onboarding tour."""
    server = build_server(settings)
    repo = tmp_path / "tour-repo"
    repo.mkdir()
    (repo / "package.json").write_text('{"name": "test-app", "dependencies": {"express": "^4.18.0"}}', encoding="utf-8")

    proj = await call(server, "track_intent", {
        "action": "init_project",
        "name": "tour-project",
        "repo_path": str(repo),
    })

    tour = await call(server, "explore_project", {
        "action": "tour",
        "project_id": proj["id"],
    })
    assert "concepts_by_band" in tour or "learner_profile" in tour
