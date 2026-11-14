"""FastMCP Resources for LearnLoop.

Exposes read-only, daemon-independent project resources:
- learnloop://project/current/briefing -> current session briefing markdown
- learnloop://project/current/due -> JSON list of due review items
- learnloop://project/current/knowledge -> JSON list of knowledge items
- learnloop://project/current/concepts -> markdown contents of concepts.md
- learnloop://project/current/queue -> JSON list of pending commit queue files

Also exposes explicit URI templates:
- learnloop://project/{project_id}/briefing
- learnloop://project/{project_id}/due
- learnloop://project/{project_id}/knowledge
- learnloop://project/{project_id}/concepts
- learnloop://project/{project_id}/queue
"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from sqlite3 import Connection
from typing import Any

from mcp.server.fastmcp import FastMCP

from learnloop.config import Settings, get_workspace_storage_dir
from learnloop.mcp.guidance import GUIDANCE_VERSION, get_canonical_guidance_markdown
from learnloop.mcp.tools.cluster import resolve_project_id
from learnloop.services import briefing_service, capture_service, knowledge_service, review_service

Db = Callable[[], AbstractContextManager[Connection]]


def resolve_resource_project(conn: Connection, project_id: str | None = None) -> tuple[str, str, bool, str | None]:
    """Resolve project id, name, and fallback metadata for MCP resources.

    Returns:
        (project_id, project_name, is_fallback, fallback_reason)
    """
    if project_id and project_id.strip():
        proj = capture_service.require_project(conn, project_id.strip())
        return str(proj["id"]), str(proj["name"]), False, None

    all_projects = conn.execute("SELECT id, name, repo_path FROM projects").fetchall()
    if not all_projects:
        raise ValueError("No project registered in LearnLoop. Call track_intent with action='init_project' first.")

    # 1. Match current working directory against registered project repositories
    try:
        cwd = Path.cwd().resolve()
        matching = []
        for p in all_projects:
            try:
                repo_p = Path(p["repo_path"]).resolve()
                if cwd == repo_p or repo_p in cwd.parents:
                    matching.append(p)
            except Exception:
                pass
        if len(matching) >= 1:
            matched = matching[0]
            return str(matched["id"]), str(matched["name"]), False, None
    except Exception:
        pass

    # 2. Unambiguous single project fallback
    if len(all_projects) == 1:
        p = all_projects[0]
        reason = (
            f"Current working directory '{Path.cwd()}' does not match registered repo path '{p['repo_path']}'; "
            f"defaulted to single registered project."
        )
        return str(p["id"]), str(p["name"]), True, reason

    # 3. Ambiguous
    proj_list = ", ".join(f"{p['name']} ({p['id']})" for p in all_projects)
    raise ValueError(
        f"Ambiguous project resolution: Current working directory '{Path.cwd()}' is not inside any registered project repository. "
        f"Found {len(all_projects)} registered projects: [{proj_list}]. "
        f"Please specify project_id explicitly (e.g. project_id='...') or open the IDE from the project directory."
    )


def _get_briefing(conn: Connection, pid: str, pname: str, is_fallback: bool, fallback_reason: str | None) -> str:
    briefing = briefing_service.get_session_briefing(conn, pid, ingest=False, touch_briefing=False)
    md = briefing_service.format_briefing_markdown(briefing)
    header_parts = [f"> **Project:** `{pname}` (`{pid}`)"]
    if is_fallback and fallback_reason:
        header_parts.append(f"> **Notice:** {fallback_reason}")
    header_str = "\n".join(header_parts) + "\n\n"
    return header_str + md


def _get_due(conn: Connection, pid: str, pname: str, is_fallback: bool, fallback_reason: str | None) -> str:
    due = review_service.review_due(conn, pid, limit=10)
    items = due.get("due", due) if isinstance(due, dict) else due
    waiting = due.get("waiting", 0) if isinstance(due, dict) else 0
    payload = {
        "project_id": pid,
        "project_name": pname,
        "fallback": is_fallback,
        "fallback_reason": fallback_reason,
        "due_items": items,
        "waiting": waiting,
    }
    return json.dumps(payload, indent=2)


def _get_knowledge(conn: Connection, pid: str, pname: str, is_fallback: bool, fallback_reason: str | None) -> str:
    items = knowledge_service.list_items(conn, pid, limit=100)
    item_list = items.get("items", items) if isinstance(items, dict) else items
    payload = {
        "project_id": pid,
        "project_name": pname,
        "fallback": is_fallback,
        "fallback_reason": fallback_reason,
        "knowledge_items": item_list,
        "total": len(item_list),
    }
    return json.dumps(payload, indent=2)


def _get_concepts(conn: Connection, pid: str, pname: str, is_fallback: bool, fallback_reason: str | None) -> str:
    proj = capture_service.require_project(conn, pid)
    repo = Path(proj["repo_path"])
    concept_path = repo / ".learn" / "concepts.md"
    if not concept_path.exists():
        ws_dir = get_workspace_storage_dir(repo)
        concept_path = ws_dir / "concepts.md"
    
    body = concept_path.read_text(encoding="utf-8") if concept_path.exists() else "# Concepts\n\nNo concepts recorded yet.\n"
    header_meta = f"<!-- project_id: {pid} | project_name: {pname} | fallback: {is_fallback} -->\n"
    if is_fallback and fallback_reason:
        header_meta += f"> **Notice:** {fallback_reason}\n\n"
    return header_meta + body


def _get_queue(conn: Connection, pid: str, pname: str, is_fallback: bool, fallback_reason: str | None) -> str:
    proj = capture_service.require_project(conn, pid)
    repo = Path(proj["repo_path"])
    q_dir = get_workspace_storage_dir(repo) / "queue"
    if not q_dir.exists():
        q_dir = repo / ".learn" / "queue"
    pending_files: list[dict[str, Any]] = []
    if q_dir.exists():
        for p in sorted(q_dir.glob("*.json")):
            try:
                pending_files.append({
                    "filename": p.name,
                    "content": json.loads(p.read_text(encoding="utf-8")),
                })
            except Exception:
                pending_files.append({"filename": p.name, "error": "unreadable"})
    return json.dumps(
        {
            "project_id": pid,
            "project_name": pname,
            "fallback": is_fallback,
            "fallback_reason": fallback_reason,
            "pending_count": len(pending_files),
            "entries": pending_files,
        },
        indent=2,
    )


def register(mcp: FastMCP, db: Db, settings: Settings) -> None:
    """Register read-only FastMCP resources on the server instance."""

    # 0. Canonical & versioned agent guidance instructions
    @mcp.resource(
        "learnloop://instructions/current",
        name="canonical_guidance",
        description="Authoritative LearnLoop agent guidance and workflow contracts",
        mime_type="text/markdown",
    )
    def canonical_guidance() -> str:
        return get_canonical_guidance_markdown()

    @mcp.resource(
        "learnloop://instructions/{version}",
        name="versioned_guidance",
        description="Versioned LearnLoop agent guidance and workflow contracts",
        mime_type="text/markdown",
    )
    def versioned_guidance(version: str) -> str:
        return get_canonical_guidance_markdown()

    # 1. Current workspace resources (resolves via cwd or unambiguous single project)
    @mcp.resource(
        "learnloop://project/current/briefing",
        name="current_briefing",
        description="Current session briefing markdown (read-only, does not advance window)",
        mime_type="text/markdown",
    )
    def current_briefing() -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn)
            return _get_briefing(conn, pid, pname, is_fallback, reason)

    @mcp.resource(
        "learnloop://project/current/due",
        name="due_reviews",
        description="JSON list of knowledge items due for spaced review",
        mime_type="application/json",
    )
    def due_reviews() -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn)
            return _get_due(conn, pid, pname, is_fallback, reason)

    @mcp.resource(
        "learnloop://project/current/knowledge",
        name="knowledge_catalog",
        description="JSON list of project knowledge items and mastery levels",
        mime_type="application/json",
    )
    def knowledge_catalog() -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn)
            return _get_knowledge(conn, pid, pname, is_fallback, reason)

    @mcp.resource(
        "learnloop://project/current/concepts",
        name="concept_log",
        description="Markdown contents of project concepts.md",
        mime_type="text/markdown",
    )
    def concept_log() -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn)
            return _get_concepts(conn, pid, pname, is_fallback, reason)

    @mcp.resource(
        "learnloop://project/current/queue",
        name="commit_queue",
        description="JSON list of pending commit queue files",
        mime_type="application/json",
    )
    def commit_queue() -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn)
            return _get_queue(conn, pid, pname, is_fallback, reason)

    # 2. Explicit project resources (zero ambiguity)
    @mcp.resource(
        "learnloop://project/{project_id}/briefing",
        name="project_briefing",
        description="Project session briefing markdown by project_id",
        mime_type="text/markdown",
    )
    def project_briefing(project_id: str) -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn, project_id.strip())
            return _get_briefing(conn, pid, pname, is_fallback, reason)

    @mcp.resource(
        "learnloop://project/{project_id}/due",
        name="project_due_reviews",
        description="JSON list of due review items by project_id",
        mime_type="application/json",
    )
    def project_due_reviews(project_id: str) -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn, project_id.strip())
            return _get_due(conn, pid, pname, is_fallback, reason)

    @mcp.resource(
        "learnloop://project/{project_id}/knowledge",
        name="project_knowledge_catalog",
        description="JSON list of knowledge items by project_id",
        mime_type="application/json",
    )
    def project_knowledge_catalog(project_id: str) -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn, project_id.strip())
            return _get_knowledge(conn, pid, pname, is_fallback, reason)

    @mcp.resource(
        "learnloop://project/{project_id}/concepts",
        name="project_concept_log",
        description="Markdown contents of concepts.md by project_id",
        mime_type="text/markdown",
    )
    def project_concept_log(project_id: str) -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn, project_id.strip())
            return _get_concepts(conn, pid, pname, is_fallback, reason)

    @mcp.resource(
        "learnloop://project/{project_id}/queue",
        name="project_commit_queue",
        description="JSON list of pending commit queue files by project_id",
        mime_type="application/json",
    )
    def project_commit_queue(project_id: str) -> str:
        with db() as conn:
            pid, pname, is_fallback, reason = resolve_resource_project(conn, project_id.strip())
            return _get_queue(conn, pid, pname, is_fallback, reason)
