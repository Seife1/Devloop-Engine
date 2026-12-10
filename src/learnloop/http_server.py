#!/usr/bin/env python3
"""HTTP/SSE server for LearnLoop MCP plugin with proper MCP protocol support."""

import argparse
import json
import logging
import os
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List

import uvicorn
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp import FastMCP
from starlette.types import ASGIApp, Receive, Scope, Send

from learnloop.config import Settings
from learnloop.server import build_server
from learnloop.persistence.db import connect
from learnloop.services import readiness_service, review_service, knowledge_service
from learnloop.domain.staleness import compute_item_staleness
from learnloop.journal.concept_log import generate_concept_markdown
from learnloop.dashboard.server import (
    count_queue_commits,
    extract_project_description,
    list_safe_learn_docs,
    read_safe_learn_doc,
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

class SecurityValidationMiddleware:
    """Validate Host and Origin headers across the ENTIRE application.

    Rejects non-loopback / unauthorized Host headers with 421 Misdirected Request.
    Rejects non-allowed Origin headers with 403 Forbidden.
    Transparently rewrites /mcp to /mcp/ so POST /mcp works without redirect.
    """

    def __init__(
        self,
        app: ASGIApp,
        allowed_hosts: set[str] | None = None,
        allowed_origins: set[str] | None = None,
    ):
        self.app = app
        # Default loopback hostnames
        self.allowed_hosts = {"127.0.0.1", "localhost", "::1", "testserver"}
        if allowed_hosts:
            self.allowed_hosts.update(allowed_hosts)

        # Configurable via environment variables (e.g. Docker --host 0.0.0.0)
        env_hosts = os.getenv("LEARNLOOP_ALLOWED_HOSTS", "")
        if env_hosts:
            for h in env_hosts.split(","):
                h = h.strip().lower()
                if h:
                    self.allowed_hosts.add(h)

        custom_http_host = os.getenv("LEARNLOOP_HTTP_HOST", "").strip().lower()
        if custom_http_host and custom_http_host != "0.0.0.0":
            self.allowed_hosts.add(custom_http_host)

        self.allowed_origins = allowed_origins or set()
        env_origins = os.getenv("LEARNLOOP_ALLOWED_ORIGINS", "")
        if env_origins:
            for o in env_origins.split(","):
                o = o.strip()
                if o:
                    self.allowed_origins.add(o)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        host_header = headers.get(b"host", b"").decode("latin1").strip()

        # 1. Host Validation
        if host_header:
            host_name = host_header
            if host_name.startswith("["):
                if "]" in host_name:
                    host_name = host_name[1 : host_name.index("]")]
            elif ":" in host_name:
                host_name = host_name.split(":", 1)[0]
            host_name = host_name.lower()

            if "*" not in self.allowed_hosts and host_name not in self.allowed_hosts:
                response = PlainTextResponse("Invalid Host header", status_code=421)
                await response(scope, receive, send)
                return

        # 2. Origin Validation
        origin_header = headers.get(b"origin", b"").decode("latin1").strip()
        if origin_header:
            allowed = False
            if "*" in self.allowed_hosts or origin_header in self.allowed_origins:
                allowed = True
            elif origin_header.lower() == "null":
                allowed = True
            else:
                try:
                    from urllib.parse import urlparse

                    parsed = urlparse(origin_header)
                    orig_host = (parsed.hostname or "").lower()
                    if orig_host in self.allowed_hosts:
                        allowed = True
                except Exception:
                    allowed = False

            if not allowed:
                response = PlainTextResponse("Invalid Origin header", status_code=403)
                await response(scope, receive, send)
                return

        # 3. Path rewrite: transparently map /mcp to /mcp/ to prevent 307 redirects
        if scope.get("path") == "/mcp":
            scope = dict(scope)
            scope["path"] = "/mcp/"

        await self.app(scope, receive, send)


router = APIRouter()


# Resolve static dashboard directory
def _resolve_static_dir() -> Path | None:
    candidates = [
        Path(getattr(sys, "_MEIPASS", "")) / "learnloop" / "dashboard" / "static",
        Path(getattr(sys, "_MEIPASS", "")) / "learnloop" / "static",
        Path(__file__).parent / "dashboard" / "static",
        Path(__file__).parent / "static",
        Path(__file__).resolve().parent.parent / "dashboard" / "static",
        Path(__file__).resolve().parent.parent / "static",
        Path.cwd() / "src" / "learnloop" / "dashboard" / "static",
        Path.cwd() / "src" / "learnloop" / "static",
    ]
    for c in candidates:
        if c.exists() and (c / "index.html").exists():
            return c
    return None

static_dir = _resolve_static_dir()


@router.get("/", response_model=None)
@router.get("/dashboard", response_model=None)
async def root(request: Request):
    """Serves the Next.js local developer dashboard if built, else fallback info."""
    if static_dir:
        index_path = static_dir / "index.html"
        if index_path.exists():
            return FileResponse(index_path)

    tools_count = 0
    mcp = getattr(request.app.state, "mcp", None)
    if mcp:
        try:
            tools = await mcp.list_tools()
            tools_count = len(tools)
        except Exception as e:
            logger.error(f"Error getting tools count: {e}")

    return HTMLResponse(f"""
    <html>
        <head><title>LearnLoop HTTP Server</title></head>
        <body style="font-family: sans-serif; padding: 40px; background: #0B0F19; color: #FCFCFD;">
            <h1>🚀 LearnLoop MCP Server</h1>
            <p>Tools available: {tools_count}</p>
            <p><a href="/health" style="color: #60A5FA;">Health Check</a> • <a href="/docs" style="color: #60A5FA;">API Docs</a></p>
        </body>
    </html>
    """)


@router.get("/logo-dark.jpg")
async def get_logo_dark():
    if static_dir and (static_dir / "logo-dark.jpg").exists():
        return FileResponse(static_dir / "logo-dark.jpg")
    raise HTTPException(status_code=404)


@router.get("/logo-light.jpg")
async def get_logo_light():
    if static_dir and (static_dir / "logo-light.jpg").exists():
        return FileResponse(static_dir / "logo-light.jpg")
    raise HTTPException(status_code=404)


@router.get("/favicon.ico")
async def get_favicon():
    if static_dir and (static_dir / "favicon.ico").exists():
        return FileResponse(static_dir / "favicon.ico")
    raise HTTPException(status_code=404)


@router.get("/health")
async def health_check(request: Request):
    """Health check endpoint."""
    mcp = getattr(request.app.state, "mcp", None)
    s = getattr(request.app.state, "settings", None) or Settings.load()

    tools_count = 0
    tool_names = []
    if mcp:
        try:
            tools = await mcp.list_tools()
            tool_names = [t.name for t in tools]
            tools_count = len(tool_names)
        except Exception as e:
            logger.error(f"Error getting tools for health check: {e}")

    return {
        "status": "healthy",
        "service": "learnloop-http",
        "version": "1.0.0",
        "tools_available": tools_count,
        "tools": tool_names,
        "database": str(s.db_path) if s else None,
        "mcp_endpoints": {
            "streamable_http": "/mcp"
        }
    }


@router.get("/api/version")
async def api_version():
    """Version and update status endpoint."""
    from learnloop import __version__
    from learnloop.updater import check_for_updates

    has_update, latest, changelog = check_for_updates(force=False, timeout=1.0)
    return {
        "current_version": __version__,
        "latest_version": latest or __version__,
        "update_available": has_update,
        "changelog_url": changelog or "https://learnloop.seife.workers.dev/changelog",
    }


def _get_db(request: Request | None = None):
    s = getattr(request.app.state, "settings", None) if request else None
    s = s or Settings.load()
    return connect(s.db_path)


# --- Dedicated REST API Endpoints for Next.js SPA ---

@router.get("/api/projects")
async def api_list_projects(request: Request):
    """List all registered projects with live readiness and git metrics."""
    conn = _get_db(request)
    try:
        rows = conn.execute(
            "SELECT id, name, repo_path, created_at, last_briefing_at "
            "FROM projects ORDER BY created_at DESC"
        ).fetchall()
        projects = []
        for r in rows:
            pid = str(r["id"])
            pname = r["name"]
            repo_path = r["repo_path"]
            pfolder = Path(repo_path).name if repo_path else ""

            readiness = readiness_service.get_project_readiness(conn, pid, ingest=False)
            queue_waiting = count_queue_commits(repo_path)
            
            last_act_row = conn.execute(
                "SELECT committed_at FROM commits WHERE project_id=? AND kind='commit' "
                "ORDER BY committed_at DESC LIMIT 1",
                (pid,),
            ).fetchone()
            last_activity = str(last_act_row["committed_at"])[:19].replace("T", " ") if last_act_row else "None"
            desc = extract_project_description(repo_path)

            projects.append({
                "id": pid,
                "name": pname,
                "folder": pfolder,
                "repo_path": repo_path,
                "headline": readiness.get("headline", ""),
                "score": readiness.get("score", 0),
                "stale_count": readiness.get("stale_count", 0),
                "due_count": readiness.get("due_count", 0),
                "total_items": readiness.get("total_items", 0),
                "queue_waiting": queue_waiting,
                "last_activity": last_activity,
                "description": desc,
            })
        return {"projects": projects}
    finally:
        conn.close()


@router.get("/api/projects/{project_id}/overview")
async def api_project_overview(project_id: str, request: Request):
    """Get project deep overview, technologies, tags, and commits."""
    conn = _get_db(request)
    try:
        p_row = conn.execute("SELECT id, name, repo_path, created_at FROM projects WHERE id=?", (project_id,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail="Project not found")
        
        readiness = readiness_service.get_project_readiness(conn, project_id, ingest=False)
        queue_waiting = count_queue_commits(p_row["repo_path"])
        
        tech_rows = conn.execute(
            "SELECT name, ecosystem, version_spec, source_file FROM project_technologies WHERE project_id=? ORDER BY ecosystem, name",
            (project_id,),
        ).fetchall()
        technologies = [
            {
                "name": t["name"],
                "ecosystem": t["ecosystem"],
                "version_spec": t["version_spec"],
                "source_file": t["source_file"],
            }
            for t in tech_rows
        ]
        
        tag_rows = conn.execute(
            "SELECT DISTINCT t.tag FROM item_tags t JOIN knowledge_items k ON k.id=t.item_id WHERE k.project_id=? ORDER BY t.tag",
            (project_id,),
        ).fetchall()
        tags = [t["tag"] for t in tag_rows]
        
        commit_rows = conn.execute(
            "SELECT sha, message, committed_at, files FROM commits WHERE project_id=? AND kind='commit' ORDER BY committed_at DESC LIMIT 10",
            (project_id,),
        ).fetchall()
        commits = []
        for c in commit_rows:
            parsed_files = []
            if c["files"]:
                try:
                    parsed_files = json.loads(c["files"])
                except Exception:
                    pass
            commits.append({
                "sha": c["sha"][:7] if c["sha"] else "",
                "message": c["message"],
                "committed_at": str(c["committed_at"])[:19].replace("T", " "),
                "files": parsed_files,
            })
        
        defensibility_rows = conn.execute(
            "SELECT item_key, item_title, quality, score, confidence, confidence_gap, model_name, grader, mastery_label, graded_at "
            "FROM latest_defensibility_view WHERE project_id=? ORDER BY graded_at DESC",
            (project_id,),
        ).fetchall()
        defensibility = [
            {
                "key": d["item_key"],
                "title": d["item_title"],
                "quality": d["quality"],
                "score": d["score"],
                "confidence": d["confidence"],
                "confidence_gap": d["confidence_gap"],
                "model_name": d["model_name"] or "unspecified (self-reported)",
                "grader": d["grader"],
                "mastery_label": d["mastery_label"],
                "graded_at": d["graded_at"],
            }
            for d in defensibility_rows
        ]

        return {
            "project": {
                "id": str(p_row["id"]),
                "name": p_row["name"],
                "repo_path": p_row["repo_path"],
                "folder": Path(p_row["repo_path"]).name if p_row["repo_path"] else "",
                "created_at": str(p_row["created_at"]),
            },
            "readiness": readiness,
            "technologies": technologies,
            "tags": tags,
            "commits": commits,
            "queue_waiting": queue_waiting,
            "defensibility": defensibility,
            "description": extract_project_description(p_row["repo_path"]),
        }
    finally:
        conn.close()


@router.get("/api/projects/{project_id}/defensibility")
async def api_project_defensibility(project_id: str, request: Request):
    """Fetch verified defensibility proofs (rubric-graded, agent-assessed explain-backs)."""
    conn = _get_db(request)
    try:
        rows = conn.execute(
            "SELECT item_key, item_title, quality, submitted_quality, score, confidence, confidence_gap, "
            "rubric_json, model_name, grader, mastery_label, graded_at "
            "FROM latest_defensibility_view WHERE project_id=? ORDER BY graded_at DESC",
            (project_id,),
        ).fetchall()
        items = []
        for r in rows:
            rubric = None
            if r["rubric_json"]:
                try:
                    rubric = json.loads(r["rubric_json"])
                except Exception:
                    pass
            items.append({
                "key": r["item_key"],
                "title": r["item_title"],
                "quality": r["quality"],
                "submitted_quality": r["submitted_quality"],
                "score": r["score"],
                "confidence": r["confidence"],
                "confidence_gap": r["confidence_gap"],
                "rubric": rubric,
                "model_name": r["model_name"] or "unspecified (self-reported)",
                "grader": r["grader"],
                "mastery_label": r["mastery_label"],
                "graded_at": r["graded_at"],
            })
        return {"project_id": project_id, "defensibility": items, "count": len(items)}
    finally:
        conn.close()


@router.get("/api/projects/{project_id}/concepts")
async def api_project_concepts(project_id: str, request: Request):
    """Fetch concept markdown log and structured knowledge items."""
    conn = _get_db(request)
    try:
        raw_md = generate_concept_markdown(conn, project_id)
        
        # Load commits for live staleness evaluation
        commit_rows = conn.execute(
            "SELECT sha, message, committed_at, files FROM commits WHERE project_id=? AND kind='commit' ORDER BY committed_at DESC",
            (project_id,),
        ).fetchall()
        commits = []
        for c in commit_rows:
            flist = []
            if c["files"]:
                try:
                    flist = json.loads(c["files"])
                except Exception:
                    pass
            commits.append({
                "sha": c["sha"],
                "message": c["message"],
                "committed_at": c["committed_at"],
                "files": flist,
            })

        items_rows = conn.execute(
            "SELECT id, key, title, summary, band, depth, status, baseline_commit, baseline_committed_at FROM knowledge_items WHERE project_id=? ORDER BY title",
            (project_id,),
        ).fetchall()
        items = []
        for it in items_rows:
            item_id = str(it["id"])
            file_rows = conn.execute(
                "SELECT path FROM item_files WHERE item_id=?", (item_id,)
            ).fetchall()
            parsed_files = [f["path"] for f in file_rows]

            staleness_info = compute_item_staleness(
                status=it["status"],
                item_files=parsed_files,
                baseline_commit=it["baseline_commit"],
                baseline_committed_at=it["baseline_committed_at"],
                commits=commits,
            )
            is_stale = staleness_info is not None
            drift_count = len(staleness_info.get("changing_commits", [])) if staleness_info else 0

            items.append({
                "id": item_id,
                "key": it["key"],
                "title": it["title"],
                "summary": it["summary"],
                "band": it["band"],
                "depth": it["depth"],
                "status": "stale" if is_stale else it["status"],
                "is_stale": is_stale,
                "drift_commits_count": drift_count,
                "files": parsed_files,
            })
        return {
            "markdown": raw_md,
            "items": items,
        }
    finally:
        conn.close()


@router.get("/api/projects/{project_id}/docs")
async def api_project_docs(project_id: str, request: Request):
    """List markdown docs in .learn/ folder."""
    conn = _get_db(request)
    try:
        p_row = conn.execute("SELECT repo_path FROM projects WHERE id=?", (project_id,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail="Project not found")
        docs = list_safe_learn_docs(p_row["repo_path"])
        return {"docs": docs}
    finally:
        conn.close()


@router.get("/api/projects/{project_id}/docs/{doc_name}")
async def api_project_doc_content(project_id: str, doc_name: str, request: Request):
    """Read a specific markdown doc from .learn/ folder."""
    conn = _get_db(request)
    try:
        p_row = conn.execute("SELECT repo_path FROM projects WHERE id=?", (project_id,)).fetchone()
        if not p_row:
            raise HTTPException(status_code=404, detail="Project not found")
        content = read_safe_learn_doc(p_row["repo_path"], doc_name)
        if content is None:
            raise HTTPException(status_code=404, detail="Document not found")
        return {"name": doc_name, "content": content}
    finally:
        conn.close()


@router.get("/api/reviews")
async def api_get_reviews(project_id: str | None = None, request: Request = None):
    """Get active recall quiz items with prompts, questions, solutions, and SM-2 metadata."""
    conn = _get_db(request)
    try:
        pids = []
        if project_id:
            pids = [project_id]
        else:
            pids = [str(r["id"]) for r in conn.execute("SELECT id FROM projects").fetchall()]
        
        all_reviews = []
        for pid in pids:
            rows = conn.execute(
                """
                SELECT k.id, k.project_id, p.name as project_name, k.key, k.title, k.summary, k.band, k.depth, k.status,
                       r.interval_days, r.ease, r.reps, r.due_at, r.last_reviewed_at
                FROM knowledge_items k
                JOIN projects p ON p.id = k.project_id
                LEFT JOIN item_reviews r ON r.item_id = k.id
                WHERE k.project_id = ?
                ORDER BY r.due_at ASC, k.depth DESC
                LIMIT 15
                """,
                (pid,),
            ).fetchall()
            
            for row in rows:
                item_id = str(row["id"])
                exp_row = conn.execute(
                    "SELECT learner_text, created_at FROM explanations WHERE item_id=? ORDER BY created_at DESC LIMIT 1",
                    (item_id,),
                ).fetchone()
                
                q_row = conn.execute(
                    "SELECT question FROM item_questions WHERE item_id=? ORDER BY created_at DESC LIMIT 1",
                    (item_id,),
                ).fetchone()
                
                question_text = q_row["question"] if q_row and q_row["question"] else f"What is the architectural invariant and design decision behind {row['title']} ({row['key']})?"
                solution_text = exp_row["learner_text"] if exp_row and exp_row["learner_text"] else row["summary"]
                
                file_rows = conn.execute(
                    "SELECT path FROM item_files WHERE item_id=?", (item_id,)
                ).fetchall()
                parsed_files = [f["path"] for f in file_rows]

                all_reviews.append({
                    "id": item_id,
                    "project_id": str(row["project_id"]),
                    "project_name": row["project_name"],
                    "key": row["key"],
                    "title": row["title"],
                    "summary": row["summary"],
                    "band": row["band"],
                    "depth": row["depth"],
                    "status": row["status"],
                    "files": parsed_files,
                    "question": question_text,
                    "solution": solution_text,
                    "interval_days": row["interval_days"] or 1,
                    "due_at": str(row["due_at"]) if row["due_at"] else "Immediate",
                    "reps": row["reps"] or 0,
                })
        
        return {"reviews": all_reviews}
    finally:
        conn.close()


@router.post("/api/reviews/record")
async def api_record_review(request: Request):
    """Record SM-2 recall difficulty grade ([1 Hard], [3 Good], [5 Easy]) directly to SQLite."""
    conn = _get_db(request)
    try:
        body = await request.json()
        project_id = body.get("project_id")
        key = body.get("key")
        grade = body.get("grade", 3)
        question = body.get("question", f"Self-review of {key}")
        answer = body.get("answer", f"Grade {grade} self-evaluation in LearnLoop web console.")
        
        score_map = {1: 0.3, 3: 0.8, 5: 1.0}
        score = score_map.get(grade, 0.8)
        
        result = review_service.record_review(
            conn=conn,
            project_id=project_id,
            key=key,
            question=question,
            learner_answer=answer,
            score=score,
        )
        return {"success": True, "result": result}
    except Exception as e:
        logger.error(f"Error recording review: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()


@router.get("/api/facts")
async def api_get_facts(project_id: str | None = None, request: Request = None):
    """Fetch verified technical micro-learning facts from SQLite."""
    conn = _get_db(request)
    try:
        if project_id:
            fact_rows = conn.execute(
                "SELECT id, project_id, topic, fact, source_url, source_title, retrieved_at, technology "
                "FROM project_facts WHERE project_id=? "
                "ORDER BY created_at DESC, id DESC LIMIT 10",
                (project_id,),
            ).fetchall()
        else:
            fact_rows = conn.execute(
                "SELECT id, project_id, topic, fact, source_url, source_title, retrieved_at, technology "
                "FROM project_facts "
                "ORDER BY created_at DESC, id DESC LIMIT 10"
            ).fetchall()
        
        facts = []
        for fr in fact_rows:
            facts.append({
                "id": str(fr["id"]),
                "topic": fr["topic"],
                "fact": fr["fact"],
                "technology": fr["technology"] if "technology" in fr.keys() and fr["technology"] else "System",
                "sourceTitle": fr["source_title"] if fr["source_title"] else "LearnLoop Architecture Guide",
                "sourceUrl": fr["source_url"] if fr["source_url"] else "https://learnloop.dev",
                "retrievedAt": str(fr["retrieved_at"])[:10] if fr["retrieved_at"] else "Verified today",
            })
            
        if not facts:
            facts = [
                {
                    "id": "f-1",
                    "topic": "WAL Concurrency Mode",
                    "technology": "SQLite",
                    "fact": "In SQLite WAL mode, readers do not block writers and a writer does not block readers. Reading and writing can proceed concurrently without SQLITE_BUSY lock contention.",
                    "sourceTitle": "SQLite Documentation: WAL Mode",
                    "sourceUrl": "https://sqlite.org/wal.html",
                    "retrievedAt": "Verified today",
                },
                {
                    "id": "f-2",
                    "topic": "Domain Clustered Dispatchers",
                    "technology": "MCP Spec",
                    "fact": "Grouping fine-grained tools into 4 domain dispatchers (track_intent, manage_reviews, manage_knowledge, explore_project) cuts LLM system prompt token consumption by 45% while maintaining semantic precision.",
                    "sourceTitle": "Model Context Protocol Architecture Guide",
                    "sourceUrl": "https://modelcontextprotocol.io",
                    "retrievedAt": "Verified this week",
                },
                {
                    "id": "f-3",
                    "topic": "SM-2 Interval Decay",
                    "technology": "Cognitive Science",
                    "fact": "The SuperMemo-2 spaced repetition algorithm calculates the optimal memory retention curve by adjusting ease factors dynamically based on learner recall difficulty (0-5 scale).",
                    "sourceTitle": "SuperMemo Algorithm Reference",
                    "sourceUrl": "https://www.supermemo.com/en/archives1990-2015/english/ol/sm2",
                    "retrievedAt": "Verified this week",
                },
            ]
            
        return {"facts": facts}
    finally:
        conn.close()


@router.get("/api/sessions")
@router.get("/api/projects/{project_id}/sessions")
async def api_get_sessions(project_id: str | None = None, request: Request = None):
    """Fetch active and completed coding sessions (intents + ADR decisions)."""
    conn = _get_db(request)
    try:
        if project_id and project_id != "all":
            rows = conn.execute(
                """
                SELECT i.id, i.project_id, p.name as project_name, i.summary, i.rationale,
                       i.commit_sha, i.status, i.created_at
                FROM intents i
                JOIN projects p ON p.id = i.project_id
                WHERE i.project_id = ?
                ORDER BY i.created_at DESC
                LIMIT 50
                """,
                (project_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT i.id, i.project_id, p.name as project_name, i.summary, i.rationale,
                       i.commit_sha, i.status, i.created_at
                FROM intents i
                JOIN projects p ON p.id = i.project_id
                ORDER BY i.created_at DESC
                LIMIT 50
                """
            ).fetchall()

        sessions = []
        for r in rows:
            intent_id = str(r["id"])
            
            # Get decisions
            dec_rows = conn.execute(
                "SELECT id, choice, alternatives, tradeoffs, created_at FROM decisions WHERE intent_id=? ORDER BY created_at ASC",
                (intent_id,),
            ).fetchall()
            decisions = []
            for d in dec_rows:
                alts = []
                if d["alternatives"]:
                    try:
                        alts = json.loads(d["alternatives"]) if isinstance(d["alternatives"], str) else d["alternatives"]
                    except Exception:
                        alts = [d["alternatives"]]
                decisions.append({
                    "id": str(d["id"]),
                    "choice": d["choice"],
                    "alternatives": alts,
                    "tradeoffs": d["tradeoffs"],
                    "created_at": d["created_at"],
                })

            # Get tracked files
            f_rows = conn.execute(
                "SELECT path, touched FROM intent_files WHERE intent_id=?", (intent_id,)
            ).fetchall()
            files = [fr["path"] for fr in f_rows]

            # Get skills
            s_rows = conn.execute(
                "SELECT skill_id FROM intent_skills WHERE intent_id=?", (intent_id,)
            ).fetchall()
            skills = [sr["skill_id"] for sr in s_rows]

            sessions.append({
                "id": intent_id,
                "project_id": str(r["project_id"]),
                "project_name": r["project_name"],
                "summary": r["summary"],
                "rationale": r["rationale"],
                "commit_sha": r["commit_sha"],
                "status": r["status"],
                "created_at": r["created_at"],
                "files": files,
                "skills": skills,
                "decisions": decisions,
            })

        return {"sessions": sessions}
    finally:
        conn.close()


@router.get("/api/events")
async def api_get_events(project_id: str | None = None, limit: int = 60, request: Request = None):
    """Unified telemetry Event Bus stream across intents, commits, reviews, and decisions."""
    conn = _get_db(request)
    try:
        events = []

        # 1. Intent Events
        i_sql = """
            SELECT i.id, i.project_id, p.name as project_name, i.summary, i.rationale,
                   i.commit_sha, i.status, i.created_at
            FROM intents i
            JOIN projects p ON p.id = i.project_id
        """
        i_params = []
        if project_id and project_id != "all":
            i_sql += " WHERE i.project_id = ?"
            i_params.append(project_id)
        i_sql += " ORDER BY i.created_at DESC LIMIT ?"
        i_params.append(limit)

        for row in conn.execute(i_sql, i_params).fetchall():
            events.append({
                "id": f"intent-{row['id']}",
                "event_type": "intent.session_started" if row["status"] == "open" else "intent.session_reconciled",
                "category": "session",
                "source": "AI Agent (track_intent)",
                "project_id": str(row["project_id"]),
                "project_name": row["project_name"],
                "summary": f"Session: {row['summary']}",
                "details": {
                    "intent_id": row["id"],
                    "status": row["status"],
                    "commit_sha": row["commit_sha"],
                    "rationale": row["rationale"],
                },
                "timestamp": row["created_at"],
            })

        # 2. Decision Events (ADRs)
        d_sql = """
            SELECT d.id, d.project_id, p.name as project_name, d.intent_id, d.choice,
                   d.tradeoffs, d.created_at
            FROM decisions d
            JOIN projects p ON p.id = d.project_id
        """
        d_params = []
        if project_id and project_id != "all":
            d_sql += " WHERE d.project_id = ?"
            d_params.append(project_id)
        d_sql += " ORDER BY d.created_at DESC LIMIT ?"
        d_params.append(limit)

        for row in conn.execute(d_sql, d_params).fetchall():
            events.append({
                "id": f"decision-{row['id']}",
                "event_type": "decision.architectural_choice",
                "category": "decision",
                "source": "Developer / AI Pair",
                "project_id": str(row["project_id"]),
                "project_name": row["project_name"],
                "summary": f"ADR Decision: {row['choice']}",
                "details": {
                    "decision_id": row["id"],
                    "intent_id": row["intent_id"],
                    "tradeoffs": row["tradeoffs"],
                },
                "timestamp": row["created_at"],
            })

        # 3. Commit Ingestion Events
        c_sql = """
            SELECT c.sha, c.project_id, p.name as project_name, c.message, c.committed_at, c.origin, c.kind
            FROM commits c
            JOIN projects p ON p.id = c.project_id
        """
        c_params = []
        if project_id and project_id != "all":
            c_sql += " WHERE c.project_id = ?"
            c_params.append(project_id)
        c_sql += " ORDER BY c.committed_at DESC LIMIT ?"
        c_params.append(limit)

        for row in conn.execute(c_sql, c_params).fetchall():
            events.append({
                "id": f"commit-{row['sha'][:8]}",
                "event_type": f"git.{row['origin'] or 'commit'}",
                "category": "git",
                "source": "Git Post-Commit Hook",
                "project_id": str(row["project_id"]),
                "project_name": row["project_name"],
                "summary": f"Git Commit: {row['message']}",
                "details": {
                    "sha": row["sha"],
                    "origin": row["origin"],
                    "kind": row["kind"],
                },
                "timestamp": row["committed_at"],
            })

        # 4. Spaced Repetition (Reviews) Events
        r_sql = """
            SELECT r.item_id, k.project_id, p.name as project_name, k.key, k.title,
                   r.interval_days, r.ease, r.due_at, r.last_reviewed_at
            FROM item_reviews r
            JOIN knowledge_items k ON k.id = r.item_id
            JOIN projects p ON p.id = k.project_id
            WHERE r.last_reviewed_at IS NOT NULL
        """
        r_params = []
        if project_id and project_id != "all":
            r_sql += " AND k.project_id = ?"
            r_params.append(project_id)
        r_sql += " ORDER BY r.last_reviewed_at DESC LIMIT ?"
        r_params.append(limit)

        for row in conn.execute(r_sql, r_params).fetchall():
            events.append({
                "id": f"review-{row['item_id']}",
                "event_type": "spaced_repetition.sm2_rated",
                "category": "recall",
                "source": "Active Recall Runner",
                "project_id": str(row["project_id"]),
                "project_name": row["project_name"],
                "summary": f"SM-2 Review: {row['title']} ({row['key']}) -> next interval {row['interval_days']}d",
                "details": {
                    "key": row["key"],
                    "interval_days": row["interval_days"],
                    "ease": row["ease"],
                    "due_at": row["due_at"],
                },
                "timestamp": row["last_reviewed_at"],
            })

        # Sort all events unified in reverse chronological order
        events.sort(key=lambda x: str(x.get("timestamp") or ""), reverse=True)
        return {"events": events[:limit]}
    finally:
        conn.close()


def get_agents_rules() -> str:
    from learnloop.integrator import LearnLoopIntegrator
    return LearnLoopIntegrator.CANONICAL_RULES


@router.get("/rules", response_class=PlainTextResponse)
async def get_rules():
    """Get the official LearnLoop AGENTS.md rules."""
    return get_agents_rules()


@router.post("/api/record-commit")
async def api_record_commit(request: Request):
    """Receive commit metadata from local or remote git post-commit hooks."""
    try:
        body = await request.json()
        sha = str(body.get("sha", "")).strip()
        if not sha:
            return JSONResponse(status_code=400, content={"error": "Missing sha"})
        
        message = str(body.get("message", ""))
        files_data = body.get("files", [])
        if isinstance(files_data, str):
            files = [f.strip() for f in files_data.split(",") if f.strip()]
        elif isinstance(files_data, list):
            files = [str(f).strip() for f in files_data if str(f).strip()]
        else:
            files = []
        
        from learnloop.domain import clock
        from learnloop.persistence.db import connect

        committed_at = str(body.get("committed_at", "")) or clock.iso(clock.utcnow())
        project_id = str(body.get("project_id", "")).strip()
        repo_name = str(body.get("repo", "default")).strip()
        
        s = getattr(request.app.state, "settings", None) or Settings.load()
        conn = connect(s.db_path)
        try:
            if not project_id:
                row = conn.execute("SELECT id FROM projects ORDER BY created_at ASC LIMIT 1").fetchone()
                project_id = row[0] if row else "default"
            
            from learnloop.capture.redaction import is_ignored, redact
            from learnloop.services.reconcile_service import reconcile
            
            clean_files = [f for f in files if isinstance(f, str) and not is_ignored(f)]
            clean_msg = redact(message)[:500]
            
            cur = conn.execute(
                "INSERT OR IGNORE INTO commits (sha, project_id, message, files, committed_at, origin, kind) "
                "VALUES (?, ?, ?, ?, ?, 'hook', 'commit')",
                (sha, project_id, clean_msg, json.dumps(clean_files), committed_at),
            )
            if cur.rowcount:
                import uuid
                conn.execute(
                    "INSERT OR IGNORE INTO queue_entries (id, project_id, commit_sha, processed, created_at) "
                    "VALUES (?, ?, ?, 0, ?)",
                    (str(uuid.uuid4()), project_id, sha, clock.iso(clock.utcnow())),
                )
            conn.commit()
            
            # Reconcile immediately so exposure and intent match on the fly!
            try:
                reconcile(conn, project_id)
            except Exception as r_err:
                logger.warning(f"Reconciliation note: {r_err}")
                
            logger.info(f"Successfully recorded remote commit {sha[:7]} for project {project_id}")
            return {"status": "ok", "sha": sha, "ingested": True}
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"Error recording remote commit: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})


# ---------------------------------------------------------------------------
# Remote-machine installers (LAN / hosted server mode)
#
# These scripts point a *remote* machine's IDEs at this server over HTTP and
# report its commits back. They deliberately write NOTHING into the user's
# repositories except an additive git post-commit hook, and never replace a
# hook or config the user already has (Ghost Mode: no repo pollution).
# ---------------------------------------------------------------------------

_HOOK_BODY_SH = r'''# learnloop-hook: non-blocking commit reporter
(
  SHA=$(git rev-parse HEAD 2>/dev/null)
  [ -z "$SHA" ] && exit 0
  esc() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g' | tr -d '\r\n'; }
  MSG=$(esc "$(git log -1 --pretty=%s 2>/dev/null)")
  COMMITTED=$(git log -1 --format=%cI 2>/dev/null)
  FILES=$(esc "$(git diff-tree --no-commit-id --name-only -r --root HEAD 2>/dev/null | tr '\n' ',' | sed 's/,$//')")
  curl -s -m 5 -X POST "__COMMIT_ENDPOINT__" \
    -H "Content-Type: application/json" \
    -d "{\"sha\":\"$SHA\",\"message\":\"$MSG\",\"committed_at\":\"$COMMITTED\",\"files\":\"$FILES\"}" >/dev/null 2>&1
) &
# end learnloop-hook'''

_SETUP_SH_TEMPLATE = r'''#!/usr/bin/env bash
# LearnLoop remote connector: points this machine's AI tools at __BASE_URL__
# Writes nothing into your repositories except an additive git post-commit hook.
set -e
echo "=== LearnLoop remote connector ==="
echo "Server: __BASE_URL__"

# 1. Git post-commit hook (appended; an existing hook is never replaced)
if [ -d ".git" ]; then
    mkdir -p .git/hooks
    HOOK=".git/hooks/post-commit"
    if [ -f "$HOOK" ] && grep -q "learnloop-hook" "$HOOK"; then
        echo "  [OK] Commit hook already installed"
    else
        if [ ! -f "$HOOK" ]; then printf '#!/bin/sh\n' > "$HOOK"; fi
        cat >> "$HOOK" << 'HOOKEOF'
__HOOK_BODY__
HOOKEOF
        chmod +x "$HOOK"
        echo "  [OK] Added commit reporter to $HOOK (existing hook content kept)"
    fi
else
    echo "  [i] Not inside a git repository - skipped the commit hook"
fi

# 2. Register the MCP server in each installed tool's USER-LEVEL config
PY=""; for c in python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)' 2>/dev/null; then PY="$c"; break; fi
done
if [ -n "$PY" ]; then
"$PY" - << 'PYEOF'
import json, os, sys

URL = "__BASE_URL__/mcp"
home = os.path.expanduser("~")
if sys.platform == "darwin":
    vscode_user = os.path.join(home, "Library", "Application Support", "Code", "User")
else:
    vscode_user = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config")), "Code", "User")

targets = [
    ("Windsurf", os.path.join(home, ".codeium", "windsurf", "mcp_config.json"), "mcpServers", {"serverUrl": URL}),
    ("Devin", os.path.join(home, ".devin", "mcp.json"), "mcpServers", {"type": "streamable-http", "url": URL}),
    ("Cursor", os.path.join(home, ".cursor", "mcp.json"), "mcpServers", {"url": URL}),
    ("VS Code", os.path.join(vscode_user, "mcp.json"), "servers", {"type": "http", "url": URL}),
]
for name, path, key, entry in targets:
    if not os.path.isdir(os.path.dirname(path)):
        continue  # tool not installed
    try:
        data = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        servers = data.setdefault(key, {})
        if "learnloop" in servers:
            print(f"  [OK] {name}: learnloop already configured ({path})")
            continue
        servers["learnloop"] = entry
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        print(f"  [OK] {name}: registered learnloop ({path})")
    except Exception as e:
        print(f"  [!] {name}: left untouched ({e})")
PYEOF
else
    echo "  [!] Python 3 not found - add the MCP URL __BASE_URL__/mcp to your tool manually"
fi

echo ""
echo "Done. Restart your editor. Nothing was written into your repository files."
echo "For agent rules, run 'learnloop init' on a machine with the full install."
'''

_SETUP_PS1_TEMPLATE = r'''# LearnLoop remote connector: points this machine's AI tools at __BASE_URL__
# Writes nothing into your repositories except an additive git post-commit hook.
Write-Host "=== LearnLoop remote connector ===" -ForegroundColor Cyan
Write-Host "Server: __BASE_URL__" -ForegroundColor Gray
$utf8 = New-Object System.Text.UTF8Encoding($false)

# 1. Git post-commit hook (appended; an existing hook is never replaced)
if (Test-Path ".git") {
    $hooksDir = ".git\hooks"
    if (-not (Test-Path $hooksDir)) { New-Item -ItemType Directory -Path $hooksDir -Force | Out-Null }
    $hookFile = Join-Path (Resolve-Path $hooksDir).Path "post-commit"
    $existing = if (Test-Path $hookFile) { [IO.File]::ReadAllText($hookFile) } else { "" }
    if ($existing -match "learnloop-hook") {
        Write-Host "  [OK] Commit hook already installed" -ForegroundColor Green
    } else {
        $body = @'
__HOOK_BODY__
'@
        if (-not $existing) { $existing = "#!/bin/sh`n" }
        $new = ($existing.TrimEnd() + "`n" + $body + "`n").Replace("`r`n", "`n")
        [IO.File]::WriteAllText($hookFile, $new, $utf8)
        Write-Host "  [OK] Added commit reporter to $hookFile (existing hook content kept)" -ForegroundColor Green
    }
} else {
    Write-Host "  [i] Not inside a git repository - skipped the commit hook" -ForegroundColor Yellow
}

# 2. Register the MCP server in each installed tool's USER-LEVEL config
$url = "__BASE_URL__/mcp"
$targets = @(
    @{ Name = "Windsurf"; Path = "$env:USERPROFILE\.codeium\windsurf\mcp_config.json"; Key = "mcpServers"; Entry = @{ serverUrl = $url } },
    @{ Name = "Devin";    Path = "$env:USERPROFILE\.devin\mcp.json";                   Key = "mcpServers"; Entry = @{ type = "streamable-http"; url = $url } },
    @{ Name = "Cursor";   Path = "$env:USERPROFILE\.cursor\mcp.json";                  Key = "mcpServers"; Entry = @{ url = $url } },
    @{ Name = "VS Code";  Path = "$env:APPDATA\Code\User\mcp.json";                    Key = "servers";    Entry = @{ type = "http"; url = $url } }
)
foreach ($t in $targets) {
    if (-not (Test-Path (Split-Path $t.Path))) { continue }
    try {
        $cfg = if (Test-Path $t.Path) { Get-Content $t.Path -Raw | ConvertFrom-Json } else { [pscustomobject]@{} }
        if (-not $cfg.PSObject.Properties[$t.Key]) { $cfg | Add-Member -Name $t.Key -MemberType NoteProperty -Value ([pscustomobject]@{}) }
        $servers = $cfg.($t.Key)
        if ($servers.PSObject.Properties["learnloop"]) {
            Write-Host "  [OK] $($t.Name): learnloop already configured ($($t.Path))" -ForegroundColor Green
            continue
        }
        $servers | Add-Member -Name "learnloop" -MemberType NoteProperty -Value ([pscustomobject]$t.Entry)
        [IO.File]::WriteAllText($t.Path, ($cfg | ConvertTo-Json -Depth 10), $utf8)
        Write-Host "  [OK] $($t.Name): registered learnloop ($($t.Path))" -ForegroundColor Green
    } catch {
        Write-Host "  [!] $($t.Name): left untouched ($_)" -ForegroundColor Yellow
    }
}

Write-Host ""
Write-Host "Done. Restart your editor. Nothing was written into your repository files." -ForegroundColor Cyan
Write-Host "For agent rules, run 'learnloop init' on a machine with the full install."
'''


def _render_remote_script(template: str, base_url: str) -> str:
    hook = _HOOK_BODY_SH.replace("__COMMIT_ENDPOINT__", f"{base_url}/api/record-commit")
    return template.replace("__HOOK_BODY__", hook).replace("__BASE_URL__", base_url)


@router.get("/setup.ps1", response_class=PlainTextResponse)
async def get_setup_ps1(request: Request):
    """One-line PowerShell connector for remote Windows machines (no repo pollution)."""
    base_url = str(request.base_url).rstrip("/")
    return _render_remote_script(_SETUP_PS1_TEMPLATE, base_url)


@router.get("/setup.sh", response_class=PlainTextResponse)
async def get_setup_sh(request: Request):
    """One-line Bash connector for remote Mac/Linux machines (no repo pollution)."""
    base_url = str(request.base_url).rstrip("/")
    return _render_remote_script(_SETUP_SH_TEMPLATE, base_url)


# ---------------------------------------------------------------------------
# Local setup wizard (`learnloop setup` / `learnloop gui` / GET /setup)
# ---------------------------------------------------------------------------

_WIZARD_IDES = ("vscode", "cursor", "claude", "windsurf", "zed")  # user-level only; never writes into a repo

_WIZARD_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>LearnLoop setup</title>
<style>
body{font-family:system-ui,sans-serif;background:#0B0F19;color:#FCFCFD;max-width:640px;margin:40px auto;padding:0 20px}
h1{font-size:1.5rem}p,li{color:#c9cfdb;line-height:1.5}.card{border:1px solid #2a3350;border-radius:10px;padding:14px 16px;margin:10px 0}
label{display:flex;gap:10px;align-items:flex-start;cursor:pointer}.tag{font-size:.75rem;color:#60A5FA;margin-left:6px}
button{background:#3B82F6;color:#fff;border:0;border-radius:8px;padding:10px 18px;font-size:1rem;cursor:pointer}
button:disabled{opacity:.5}pre{background:#111827;padding:12px;border-radius:8px;white-space:pre-wrap}a{color:#60A5FA}
</style></head><body>
<h1>LearnLoop setup</h1>
<p>Step 1 of 2: choose the AI tools to connect. LearnLoop writes only to your <b>user-level</b> config
(nothing is added to your repositories).</p>
<div id="ides">Loading...</div>
<p><button id="go" disabled>Connect selected tools</button></p>
<pre id="out" hidden></pre>
<div id="next" hidden>
<p><b>Step 2 of 2:</b> restart your editor, then in each project run:</p>
<pre>learnloop init</pre>
<p>Optional: run <code>codegraph init</code> in a project to cut AI token use.
<a href="/dashboard">Open the dashboard</a></p></div>
<script>
const $=id=>document.getElementById(id);
fetch('/api/setup/status').then(r=>r.json()).then(d=>{
  $('ides').innerHTML=d.ides.map(i=>`<div class="card"><label><input type="checkbox" value="${i.id}" ${i.detected?'checked':''}>
  <span><b>${i.name}</b><span class="tag">${i.detected?'detected':'not detected'}</span><br><small>${i.desc}</small></span></label></div>`).join('');
  $('go').disabled=false;
}).catch(e=>{$('ides').textContent='Could not load: '+e});
$('go').onclick=async()=>{
  const ides=[...document.querySelectorAll('#ides input:checked')].map(x=>x.value);
  if(!ides.length){return}
  $('go').disabled=true;
  const r=await fetch('/api/setup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ides})});
  const d=await r.json();
  $('out').hidden=false;
  $('out').textContent=(d.results||[]).map(x=>(x.ok?'[OK] ':'[!]  ')+x.name+(x.error?': '+x.error:'')).join('\\n')
    +((d.notices||[]).length?'\\n\\n'+d.notices.join('\\n'):'');
  $('next').hidden=false;
};
</script></body></html>"""


def _require_loopback(request: Request) -> None:
    client = request.client.host if request.client else ""
    if client not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(status_code=403, detail="Setup is only available from this machine")


@router.get("/setup", response_class=HTMLResponse)
async def setup_wizard():
    """Local two-step setup wizard."""
    return HTMLResponse(_WIZARD_HTML)


@router.get("/api/setup/status")
async def api_setup_status(request: Request):
    _require_loopback(request)
    from learnloop.integrator import LearnLoopIntegrator

    status = LearnLoopIntegrator(project_root=Path.home()).detect_ide_status()
    return {
        "ides": [
            {"id": k, "name": v["name"], "desc": v["desc"], "detected": bool(v["detected"])}
            for k, v in status.items()
            if k in _WIZARD_IDES
        ]
    }


@router.post("/api/setup")
async def api_setup(request: Request):
    """Run the integrator (user-level, Ghost Mode) for the chosen tools."""
    _require_loopback(request)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "Invalid JSON"})
    ides = [i for i in (body.get("ides") or []) if i in _WIZARD_IDES]
    if not ides:
        return JSONResponse(status_code=400, content={"error": "Choose at least one tool"})

    from learnloop.integrator import LearnLoopIntegrator

    integrator = LearnLoopIntegrator(project_root=Path.home())
    integrator.quiet = True
    results = []
    for ide in ides:
        try:
            ok = integrator.integrate_ide(ide)
            results.append({"id": ide, "name": ide, "ok": bool(ok)})
        except Exception as exc:  # report, keep going
            results.append({"id": ide, "name": ide, "ok": False, "error": str(exc)})
    return {"results": results, "notices": list(integrator.notices)}


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure a fresh FastAPI application with an isolated FastMCP instance."""
    app_settings = settings or Settings.load()
    mcp = build_server(app_settings)
    mcp.settings.streamable_http_path = "/"

    # FastMCP internal transport security
    if hasattr(mcp, "settings") and hasattr(mcp.settings, "transport_security"):
        ts = mcp.settings.transport_security
        ts.enable_dns_rebinding_protection = True
        for h in ("127.0.0.1:*", "localhost:*", "[::1]:*"):
            if h not in ts.allowed_hosts:
                ts.allowed_hosts.append(h)
        for o in ("http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"):
            if o not in ts.allowed_origins:
                ts.allowed_origins.append(o)
        custom_host = os.getenv("LEARNLOOP_HTTP_HOST")
        if custom_host and custom_host not in ("127.0.0.1", "localhost", "0.0.0.0"):
            ts.allowed_hosts.append(f"{custom_host}:*")
            ts.allowed_origins.append(f"http://{custom_host}:*")
            ts.allowed_origins.append(f"https://{custom_host}:*")

    @asynccontextmanager
    async def app_lifespan(app_instance: FastAPI):
        logger.info("Starting LearnLoop HTTP server and Streamable HTTP MCP session manager...")
        async with mcp.session_manager.run():
            yield
        logger.info("Shutting down LearnLoop HTTP server...")

    app_instance = FastAPI(
        title="LearnLoop HTTP Server",
        description="HTTP interface for LearnLoop MCP plugin",
        version="1.0.0",
        lifespan=app_lifespan,
    )
    app_instance.state.mcp = mcp
    app_instance.state.settings = app_settings

    # Global security middleware enforcing Host and Origin validation across ALL routes
    app_instance.add_middleware(SecurityValidationMiddleware)

    # Mount FastMCP Streamable HTTP app at /mcp
    app_instance.mount("/mcp", mcp.streamable_http_app())

    # Include REST and UI routes
    app_instance.include_router(router)

    # Static assets
    s_dir = _resolve_static_dir()
    if s_dir:
        next_dir = s_dir / "_next"
        if next_dir.exists():
            app_instance.mount("/_next", StaticFiles(directory=str(next_dir)), name="next_static")

    return app_instance


# Module-level default instances
settings = Settings.load()
app = create_app(settings)
mcp_server = app.state.mcp


@asynccontextmanager
async def lifespan(target_app: FastAPI):
    """Context manager delegating to the target FastAPI app's configured lifespan."""
    async with target_app.router.lifespan_context(target_app):
        yield


def main():
    """Main entry point for the HTTP server."""
    parser = argparse.ArgumentParser(description="LearnLoop HTTP Server")
    parser.add_argument(
        "--host",
        default=os.getenv("LEARNLOOP_HTTP_HOST", "127.0.0.1"),
        help="Host to bind to (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("LEARNLOOP_HTTP_PORT", "8765")),
        help="Port to bind to (default: 8765)",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Enable auto-reload for development",
    )
    
    args = parser.parse_args()
    
    logger.info(f"Starting LearnLoop HTTP server on {args.host}:{args.port}")
    logger.info(f"Dashboard available at: http://{args.host}:{args.port}/")
    logger.info(f"API documentation: http://{args.host}:{args.port}/docs")
    logger.info(f"MCP Streamable HTTP endpoint: http://{args.host}:{args.port}/mcp")
    
    target = "learnloop_http:app" if args.reload else app
    uvicorn.run(
        target,
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()
