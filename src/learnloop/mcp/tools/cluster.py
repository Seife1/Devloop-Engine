"""Domain-clustered MCP tools for LearnLoop.

Groups 17 fine-grained tools into 4 cohesive functional domains:
1. track_intent: Intent declaration, decisions, commit reconciliation, project init.
2. manage_reviews: Session briefings, due reviews, SM-2 grading, and snoozing.
3. manage_knowledge: Item registration, catalog listing, readiness metrics, explain-backs.
4. explore_project: Codebase tours, tech detection, verified insights, profile settings.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
import logging
from pathlib import Path
from sqlite3 import Connection
from typing import Annotated, Any, Literal

log = logging.getLogger(__name__)

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from learnloop.capture import queue
from learnloop.config import Settings
from learnloop.mcp.guidance import build_status_and_guidance_payload
from learnloop.mcp.schemas import (
    FilePath,
    ItemBand,
    ItemKey,
    ItemKind,
    ItemStatus,
    ItemSummary,
    ItemTitle,
    LearnerAnswerText,
    LearnerAudience,
    LearnerGoal,
    LearnerProfileLevel,
    Limit,
    LongText,
    ReviewLimit,
    ReviewQuestionText,
    Score,
    SelfRating,
    ShortText,
    SkillId,
    SnoozeDays,
)
from learnloop.services import (
    briefing_service,
    capture_service,
    explanation_service,
    fact_service,
    knowledge_service,
    profile_service,
    readiness_service,
    reconcile_service,
    review_service,
    technology_service,
    tour_service,
)

Db = Callable[[], AbstractContextManager[Connection]]


def resolve_project_id(conn: Connection, project_id: str | None = None) -> str:
    """Resolve project_id from argument, current workspace directory, or unambiguous single project.

    Raises ValueError if ambiguous (multiple projects exist and current working directory does not match).
    """
    if project_id and project_id.strip():
        return project_id.strip()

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
                    matching.append(str(p["id"]))
            except (OSError, ValueError) as exc:
                log.debug("Path resolution skipped for project %s: %s", p.get("id"), exc)
        if len(matching) >= 1:
            return matching[0]
    except Exception as exc:
        log.debug("Failed to resolve current working directory: %s", exc)

    # 2. Unambiguous single project fallback
    if len(all_projects) == 1:
        return str(all_projects[0]["id"])

    # 3. Ambiguous: Multiple projects and cwd does not match any of them
    proj_list = ", ".join(f"{p['name']} ({p['id']})" for p in all_projects)
    raise ValueError(
        f"Ambiguous project resolution: Current working directory '{Path.cwd()}' is not inside any registered project repository. "
        f"Found {len(all_projects)} registered projects: [{proj_list}]. "
        f"Please specify project_id explicitly (e.g. project_id='...') or open the IDE from the project directory."
    )


def register(mcp: FastMCP, db: Db, settings: Settings) -> None:
    """Register the 4 clustered domain tools."""

    @mcp.tool()
    def track_intent(
        action: Literal["start_session", "log_decision", "reconcile", "init_project"] = "start_session",
        project_id: str | None = None,
        summary: LongText | None = None,
        files: Annotated[list[FilePath], Field(max_length=50)] | None = None,
        rationale: LongText | None = None,
        skills: Annotated[list[SkillId], Field(min_length=0, max_length=8)] = [],  # noqa: B006
        choice: ShortText | None = None,
        alternatives: Annotated[list[ShortText], Field(max_length=6)] | None = None,
        tradeoffs: LongText | None = None,
        intent_id: str | None = None,
        commit_sha: str | None = None,
        name: ShortText | None = None,
        repo_path: ShortText | None = None,
    ) -> dict[str, Any]:
        """Track learning intents, decisions, commit reconciliation, and project registration.

        Authoritative Guide: learnloop://instructions/current
        Workflows:
        - Before coding: track_intent(action="start_session", summary="...", files=[...])
        - Architectural trade-offs: track_intent(action="log_decision", choice="...", alternatives=[...], tradeoffs="...")
        - After git commit: track_intent(action="reconcile") to ingest commits and update briefing.
        - First-time setup: track_intent(action="init_project", name="...", repo_path="...")

        Actions:
        - 'start_session': Declare what you will build before coding (summary, files, optional rationale/skills).
        - 'log_decision': Record an architectural or design choice (choice, alternatives, tradeoffs).
        - 'reconcile': Ingest queued git commits and verify learning exposures.
        - 'init_project': First-time project setup (name, repo_path). Not needed if already initialized.
        """
        with db() as conn:
            if action == "init_project":
                if not name or not repo_path:
                    raise ValueError("name and repo_path are required for init_project.")
                init_res = capture_service.start_project(conn, name, repo_path)
                return {
                    **init_res,
                    "guidance": {
                        "resource_uri": "learnloop://instructions/current",
                        "action": "explore_project(action='guidance')",
                    },
                }

            pid = resolve_project_id(conn, project_id)

            if action == "start_session":
                if not summary:
                    raise ValueError("summary is required for start_session.")
                result = capture_service.start_skill_session(
                    conn, pid, skills, summary, rationale or "", intent_id, commit_sha, files
                )
                if commit_sha:
                    reconcile_service.reconcile(conn, pid, settings.abandon_days)
                result["guidance"] = {
                    "resource_uri": "learnloop://instructions/current",
                    "action": "explore_project(action='guidance')",
                }
                return result

            elif action == "log_decision":
                if not choice or alternatives is None or not tradeoffs:
                    raise ValueError("choice, alternatives, and tradeoffs are required for log_decision.")
                return capture_service.log_decision(conn, pid, choice, alternatives, tradeoffs, intent_id)

            elif action == "reconcile":
                proj = capture_service.require_project(conn, pid)
                repo = Path(proj["repo_path"])
                stats = queue.ingest(conn, settings, pid, repo)
                reconciled = reconcile_service.reconcile(conn, pid, settings.abandon_days)
                try:
                    b = briefing_service.get_session_briefing(conn, pid, ingest=False)
                    briefing_service.write_briefing_markdown(repo, b)
                except Exception as exc:
                    log.warning("Failed to refresh BRIEFING.md during reconcile: %s", exc)
                return {**stats, **reconciled}

            raise ValueError(f"Unknown action: {action}")

    @mcp.tool()
    def manage_reviews(
        action: Literal["briefing", "due", "record", "snooze"] = "briefing",
        project_id: str | None = None,
        key: ItemKey | None = None,
        question: ReviewQuestionText | None = None,
        learner_answer: LearnerAnswerText | None = None,
        score: Score | None = None,
        days: SnoozeDays = 7,
        limit: ReviewLimit = 3,
        review_id: int | None = None,
    ) -> dict[str, Any]:
        """Manage spaced reviews, SM-2 scheduling, session briefings, and snoozing.

        Authoritative Guide: learnloop://instructions/current
        Workflows:
        - Session catch-up: manage_reviews(action="briefing") or read learnloop://project/current/briefing
        - Daily spaced reviews: manage_reviews(action="due", limit=3)
        - Grade review: manage_reviews(action="record", key="...", question="...", learner_answer="...", score=4)
        - Snooze review: manage_reviews(action="snooze", key="...", days=7)

        Actions:
        - 'briefing': Calm session-start catch-up briefing showing changes and due items.
        - 'due': Fetch up to 3 knowledge items due for spaced review today.
        - 'record': Record learner's answer to a review question and reschedule using SM-2.
        - 'snooze': Snooze reviews for a knowledge item between 1 and 30 days.
        """
        with db() as conn:
            pid = resolve_project_id(conn, project_id)

            if action == "briefing":
                briefing = briefing_service.get_session_briefing(conn, project_id=pid)
                if isinstance(briefing, dict):
                    briefing["guidance"] = {
                        "resource_uri": "learnloop://instructions/current",
                        "action": "explore_project(action='guidance')",
                    }
                return briefing

            elif action == "due":
                return review_service.review_due(conn, project_id=pid, limit=limit)

            elif action == "record":
                missing = []
                if not key:
                    missing.append("key")
                if not question:
                    missing.append("question")
                if not learner_answer:
                    missing.append("learner_answer")
                if score is None:
                    missing.append("score")
                if missing:
                    raise ValueError(
                        f"Fields {missing} failed: key, question, learner_answer, and score are required for record. "
                        "Example: manage_reviews(action='record', key='comp_auth', question='What is token expiry?', "
                        "learner_answer='Expires after 1 hour', score=4)"
                    )
                return review_service.record_review(
                    conn,
                    project_id=pid,
                    key=key,
                    question=question,
                    learner_answer=learner_answer,
                    score=score,
                    review_id=review_id,
                )

            elif action == "snooze":
                if not key:
                    raise ValueError(
                        "Field 'key' failed: key is required for snooze. "
                        "Example: manage_reviews(action='snooze', key='comp_auth', days=7)"
                    )
                return review_service.snooze_item(conn, project_id=pid, key=key, days=days)

            raise ValueError(f"Unknown action: {action}")

    @mcp.tool()
    def manage_knowledge(
        action: Literal["register", "list", "readiness", "prompt", "answer", "explain", "defensibility"] = "list",
        project_id: str | None = None,
        key: ItemKey | None = None,
        title: ItemTitle | None = None,
        kind: ItemKind | None = None,
        band: ItemBand | None = None,
        status: ItemStatus | None = None,
        summary: ItemSummary | None = None,
        files: Annotated[list[FilePath], Field(min_length=1, max_length=12)] | None = None,
        tags: Annotated[list[Annotated[str, Field(min_length=1, max_length=40)]], Field(max_length=5)] | None = None,
        stale_only: bool = False,
        detailed: bool = False,
        limit: Limit = 30,
        cursor: str | None = None,
        learner_text: Annotated[str, Field(min_length=1, max_length=4000)] | None = None,
        score: Score | None = None,
        audience: LearnerAudience | None = None,
        depth: Annotated[int, Field(ge=1, le=5)] | None = None,
        self_rating: SelfRating | None = None,
        max_context_lines: Annotated[int, Field(ge=10, le=100)] = 50,
        question: ReviewQuestionText | None = None,
        attempt_id: str | None = None,
        key_points: list[Any] | None = None,
        rubric: dict[str, Any] | str | None = None,
        quality: Annotated[int, Field(ge=0, le=5)] | None = None,
        confidence: Annotated[int, Field(ge=1, le=5)] | None = None,
        model_name: str | None = None,
        symbols: list[str] | None = None,
    ) -> dict[str, Any]:
        """Manage project knowledge items, explain-backs, readiness metrics, and questions.

        Authoritative Guide: learnloop://instructions/current
        Workflows:
        - Register item: manage_knowledge(action="register", key="...", title="...", kind="...", band="...", files=[...], summary="...")
        - Defensibility Explain-Back (strict order):
          1. Fix points & question: manage_knowledge(action="prompt", key="...", question="...", key_points=[...])
          2. Ask ONE question in chat and wait for learner.
          3. Store learner answer: manage_knowledge(action="answer", key="...", attempt_id="...", learner_text="...", confidence=4)
          4. Grade rubric: manage_knowledge(action="explain", key="...", attempt_id="...", quality=4, rubric={...})
        - Check defensibility: manage_knowledge(action="defensibility", key="...")

        Actions:
        - 'register': Register or update a knowledge item (key, title, kind, band, files, summary).
        - 'list': List project items (optional filters: band, status, stale_only, detailed).
        - 'readiness': Get count-based readiness metrics (explained, stale, due, band counts).
        - 'prompt': Generate depth-appropriate explain-back questions (2-4) and code context.
        - 'answer': Record learner's answer first before grading (answer first, reveal later).
        - 'explain': Grade recorded answer against ground truth using structured rubric (SM-2 quality 0-5).
        - 'defensibility': View latest verified rubric results and calibration gaps per item.
        """
        with db() as conn:
            pid = resolve_project_id(conn, project_id)

            if action == "register":
                missing = []
                if not key:
                    missing.append("key")
                if not title:
                    missing.append("title")
                if not kind:
                    missing.append("kind")
                if not band:
                    missing.append("band")
                if not files:
                    missing.append("files")
                if not summary:
                    missing.append("summary")
                if missing:
                    raise ValueError(
                        f"Fields {missing} failed: key, title, kind, band, files, and summary are required for register. "
                        "Example: manage_knowledge(action='register', key='comp_auth', title='Auth Gateway', "
                        "kind='component', band='intermediate', files=['main.py'], summary='Token authentication gateway')"
                    )
                return knowledge_service.register_knowledge_item(
                    conn,
                    project_id=pid,
                    key=key,
                    title=title,
                    kind=kind,
                    band=band,
                    files=files,
                    summary=summary,
                    tags=tags,
                    symbols=symbols,
                )

            elif action == "list":
                if stale_only:
                    return knowledge_service.list_stale_items(conn, project_id=pid)
                return knowledge_service.list_items(
                    conn,
                    project_id=pid,
                    band=band,
                    status=status,
                    limit=limit,
                    cursor=cursor,
                    detailed=detailed,
                )

            elif action == "readiness":
                return readiness_service.get_project_readiness(conn, project_id=pid)

            elif action == "prompt":
                explanation_service.check_explain_schema_version(conn)
                if not key:
                    raise ValueError(
                        "Field 'key' failed: key is required for prompt. "
                        "Send key='<item_key>'. To establish rubric points before asking the learner, also send "
                        "question='...' and key_points=[{'point': '...', 'ref': 'file.py', 'evidence': '...'}, ...]."
                    )
                if key_points:
                    return explanation_service.create_pending_attempt(
                        conn, project_id=pid, key=key, key_points=key_points, question=question
                    )
                return knowledge_service.generate_item_explanation_prompt(
                    conn, project_id=pid, key=key, max_context_lines=max_context_lines
                )

            elif action == "answer":
                explanation_service.check_explain_schema_version(conn)
                missing = []
                if not key:
                    missing.append("key")
                if not learner_text:
                    missing.append("learner_text")
                if missing:
                    raise ValueError(
                        f"Fields {missing} failed: key and learner_text are required for answer. "
                        "Example: manage_knowledge(action='answer', key='comp_auth', attempt_id='exp_...', "
                        "learner_text='User answer verbatim in chat', confidence=4)"
                    )
                return explanation_service.record_answer(
                    conn,
                    project_id=pid,
                    key=key,
                    learner_text=learner_text,
                    question=question,
                    confidence=confidence or self_rating,
                    key_points=key_points,
                    attempt_id=attempt_id,
                )

            elif action == "explain":
                explanation_service.check_explain_schema_version(conn)
                if rubric is not None or attempt_id is not None or (learner_text is None and (quality is not None or score is not None)):
                    return explanation_service.grade_attempt(
                        conn,
                        project_id=pid,
                        attempt_id=attempt_id,
                        key=key,
                        rubric=rubric,
                        quality=quality,
                        score=score,
                        model_name=model_name,
                        grader="agent",
                    )
                if not key or not learner_text or score is None:
                    raise ValueError(
                        "Fields for action='explain' failed: key, learner_text, and score (or key, rubric, and quality) are required for explain. "
                        "Example for grading: manage_knowledge(action='explain', key='comp_auth', attempt_id='exp_...', "
                        "quality=4, rubric={'key_points': [...], 'covered_points': [...], 'missed_points': [...], 'evidence_notes': '...'})"
                    )
                return knowledge_service.record_explanation(
                    conn,
                    project_id=pid,
                    key=key,
                    learner_text=learner_text,
                    score=score,
                    audience=audience,
                    depth=depth,
                    self_rating=self_rating,
                )

            elif action == "defensibility":
                explanation_service.check_explain_schema_version(conn)
                return {
                    "project_id": pid,
                    "defensibility": explanation_service.get_defensibility(conn, project_id=pid, key=key),
                }

            raise ValueError(f"Unknown action: {action}")

    @mcp.tool()
    def explore_project(
        action: Literal["tour", "refresh_tech", "add_fact", "set_profile", "guidance", "refresh_index", "sync"] = "tour",
        project_id: str | None = None,
        topic: str | None = None,
        fact: str | None = None,
        source_url: str | None = None,
        source_title: str | None = None,
        retrieved_at: str | None = None,
        technology: str | None = None,
        level: LearnerProfileLevel | None = None,
        goal: LearnerGoal | None = None,
        session_minutes: Annotated[int, Field(ge=3, le=30)] | None = None,
        audience: LearnerAudience | None = None,
        max_uncovered: int = 10,
    ) -> dict[str, Any]:
        """Explore codebase walkthroughs, tech stack detection, verified insights, profile setup, and guidance.

        Authoritative Guide: learnloop://instructions/current
        Workflows:
        - Codebase tour: explore_project(action="tour")
        - Tech stack scan: explore_project(action="refresh_tech")
        - Sync project files: explore_project(action="sync") or explore_project(action="refresh_index")
        - Architecture fact: explore_project(action="add_fact", topic="...", fact="...", source_url="...", source_title="...", retrieved_at="...")
        - Learner profile: explore_project(action="set_profile", level="...", goal="...")
        - Capabilities & rules: explore_project(action="guidance")

        Actions:
        - 'tour': Plan or start interactive walkthrough (top dirs, manifests, uncovered files).
        - 'refresh_tech': Scan repository dependencies (Python, Node, Go, Rust, Docker) and sync file index.
        - 'refresh_index' / 'sync': Scan and synchronize repository file baseline snapshot and detected tech stack.
        - 'add_fact': Record a verified technical insight, origin history, or spec update (max 300 chars).
        - 'set_profile': Configure learner preferences (level, goal, session minutes, target audience).
        - 'guidance': Discover active project capabilities, rules precedence, workflows, and authoritative guide.
        """
        with db() as conn:
            pid = resolve_project_id(conn, project_id)

            if action == "tour":
                return tour_service.get_project_tour(
                    conn, project_id=pid, max_uncovered=max_uncovered, include_protocol=True
                )

            elif action == "refresh_tech":
                knowledge_service.sync_project_files(conn, pid)
                return technology_service.refresh_technologies(conn, project_id=pid)

            elif action in ("refresh_index", "sync"):
                files = knowledge_service.sync_project_files(conn, pid)
                tech = technology_service.refresh_technologies(conn, project_id=pid)
                cg_stats = None
                try:
                    repo_row = conn.execute("SELECT repo_path FROM projects WHERE id=?", (pid,)).fetchone()
                    if repo_row and repo_row["repo_path"]:
                        from learnloop.services.codegraph_service import CodeGraphService
                        cg = CodeGraphService(Path(repo_row["repo_path"]))
                        if cg.is_available:
                            stats = cg.get_stats()
                            now_s = clock.iso(clock.utcnow())
                            conn.execute(
                                "INSERT INTO codegraph_sync (project_id, last_synced_at, symbol_count, edge_count, db_path) "
                                "VALUES (?, ?, ?, ?, ?) "
                                "ON CONFLICT(project_id) DO UPDATE SET "
                                "last_synced_at=excluded.last_synced_at, symbol_count=excluded.symbol_count, "
                                "edge_count=excluded.edge_count, db_path=excluded.db_path",
                                (pid, now_s, stats.get("symbol_count", 0), stats.get("edge_count", 0), stats.get("db_path")),
                            )
                            conn.commit()
                            cg_stats = stats
                        else:
                            from learnloop.integrator import LearnLoopIntegrator
                            if LearnLoopIntegrator._resolve_codegraph_command():
                                cg_stats = {
                                    "available": False,
                                    "hint": "CodeGraph is installed but this project is not indexed. "
                                            "Run `codegraph init` in the repo root so the AI can look up code "
                                            "without grepping or reading whole files.",
                                }
                except Exception as exc:
                    log.warning("CodeGraph sync check skipped: %s", exc)

                res_payload: dict[str, Any] = {
                    "project_id": pid,
                    "indexed_files_count": len(files),
                    "technologies_count": tech.get("count", 0),
                    "status": "synchronized",
                }
                if cg_stats:
                    res_payload["codegraph"] = cg_stats
                return res_payload

            elif action == "add_fact":
                if not topic or not fact or not source_url or not source_title or not retrieved_at:
                    raise ValueError("topic, fact, source_url, source_title, and retrieved_at are required for add_fact.")
                return fact_service.add_did_you_know(
                    conn,
                    project_id=pid,
                    topic=topic,
                    fact=fact,
                    source_url=source_url,
                    source_title=source_title,
                    retrieved_at=retrieved_at,
                    technology=technology,
                )

            elif action == "set_profile":
                return profile_service.set_learner_profile(
                    conn,
                    level=level,
                    goal=goal,
                    session_minutes=session_minutes,
                    audience=audience,
                    project_id=pid,
                )

            elif action == "guidance":
                proj = capture_service.require_project(conn, pid)
                is_fallback = False
                fallback_reason = None
                try:
                    cwd = Path.cwd().resolve()
                    repo_p = Path(proj["repo_path"]).resolve()
                    if cwd != repo_p and repo_p not in cwd.parents:
                        is_fallback = True
                        fallback_reason = (
                            f"Current working directory '{cwd}' does not match registered repo path '{repo_p}'; "
                            f"defaulted to project '{proj['name']}' ({pid})."
                        )
                except Exception:
                    pass
                return build_status_and_guidance_payload(
                    project_id=str(proj["id"]),
                    project_name=str(proj["name"]),
                    repo_path=str(proj["repo_path"]),
                    is_fallback=is_fallback,
                    fallback_reason=fallback_reason,
                )

            raise ValueError(f"Unknown action: {action}")
