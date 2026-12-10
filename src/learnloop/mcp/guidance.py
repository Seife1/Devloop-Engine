"""Authoritative, canonical agent guidance for LearnLoop.

Single source of truth for:
- MCP resource: learnloop://instructions/current (and versioned URIs)
- MCP tool action: explore_project(action="guidance")
- Tool docstrings and startup capability discovery
- Rule precedence definitions between global, in-repo, and runtime guidelines
"""

from __future__ import annotations

from typing import Any

GUIDANCE_VERSION = "0.12.0"
GUIDANCE_LAST_UPDATED = "2026-11-13"
GUIDANCE_RESOURCE_URI = "learnloop://instructions/current"

CANONICAL_GUIDANCE_MARKDOWN = f"""# LearnLoop Canonical Agent Guidance

- **Version**: `{GUIDANCE_VERSION}`
- **Last Updated**: `{GUIDANCE_LAST_UPDATED}`
- **Authoritative Resource URI**: `{GUIDANCE_RESOURCE_URI}`

---

## 1. System Mission & Philosophy

LearnLoop pairs you with a human software engineer who is building with AI assistance. The central premise is:
**Exposure does not equal mastery.** When an AI writes working code, reading it feels effortless, creating an *AI illusion of competence*. True engineering competence is the learner's ability to defend their codebase, architectural trade-offs, and boundary invariants without the AI.

- **Git Commits are Ground Truth**: AI statements alone never count as verified learning. The background Git post-commit hook records commit SHAs as proof of outcome.
- **Answer-First Defense**: Never grade an explain-back without capturing the learner's own unassisted words first.
- **Diff-Grounded Rubrics**: Rubric points must cite tracked repository files or commit SHAs, never external assumptions or third-party SLAs.

---

## 2. Rule Precedence & Authority Hierarchy

When operating across different hosts, plugins, or repository configurations, resolve rule conflicts using this strict hierarchy:

1. **Core Verification Invariants (Highest Authority)**:
   - Must declare intent before writing code (`track_intent`).
   - Must never grade an explain-back without a stored learner answer.
   - Rubric key points are fixed *before* the learner answers and derive from code diffs.
   - One concept per question during reviews/interviews; no compound questions.
   - External claims (e.g. third-party SLAs) are general knowledge and must never drive scores.
   *These invariants defined in `{GUIDANCE_RESOURCE_URI}` cannot be overridden or relaxed.*

2. **Project-Specific Scope Rules (Intermediate Authority)**:
   - In-repository `.learn/rules`, `AGENTS.md`, `GEMINI.md`, or `.cursor/rules/` files may specify project-specific technical domains, testing requirements, coding conventions, and architectural boundaries.

3. **General Agent Behavior & Fallbacks (Lowest Authority)**:
   - General conversational patterns or default coding behaviors apply only where LearnLoop rules are silent.

---

## 3. Workflow Contracts

### Workflow A: Session Startup & Briefing
- **When**: Start of an active coding session, or when resuming work.
- **Actions**:
  - Read session briefing via `manage_reviews(action="briefing")` or read resource `learnloop://project/current/briefing`.
  - Check for stale knowledge items or pending reviews via `manage_reviews(action="due")`.

### Workflow B: Active Coding & Intent Declaration
- **When**: Before implementing any meaningful component, feature, or bug fix.
- **Actions**:
  1. Declare intent: `track_intent(action="start_session", summary="...", files=[...])`.
  2. When evaluating technical choices: `track_intent(action="log_decision", choice="...", alternatives=[...], tradeoffs="...")`.
  3. After user commits: the git hook captures the commit; call `track_intent(action="reconcile")` to ingest and reconcile progress.

### Workflow C: Knowledge Capture
- **When**: Immediately after creating an architectural component, pattern, or non-trivial fix.
- **Actions**:
  - Register the item: `manage_knowledge(action="register", key="...", title="...", kind="component|decision|concept|bug-fix", band="basic|intermediate|advanced", files=[...], summary="...")`.

### Workflow D: Defensibility Explain-Back (The Sparring Loop)
- **When**: Learner asks to be tested, explains a concept, or invokes `/interview` or `/teach-me`.
- **Protocol**:
  1. **Prompt & Fix Points**: Call `manage_knowledge(action="prompt", key="...", question="...", key_points=[{{"point": "...", "ref": "file.py", "evidence": "..."}}])`. Points are stored before revealing the question.
  2. **Ask ONE Question**: Ask exactly one focused question in chat.
  3. **Wait for Learner**: Do NOT reveal the rubric or answer yet.
  4. **Record Answer**: Call `manage_knowledge(action="answer", key="...", attempt_id="...", learner_text="...", confidence=4)`.
  5. **Grade with Rubric**: Call `manage_knowledge(action="explain", key="...", attempt_id="...", quality=4, rubric={{"key_points": [...], "covered_points": [...], "missed_points": [...], "evidence_notes": "..."}})`. Quality is automatically clamped by the rubric ceiling.

### Workflow E: Codebase Tour & Architecture Exploration
- **When**: User asks for an introduction, tour, or architecture breakdown.
- **Actions**:
  - Call `explore_project(action="tour")` or `explore_project(action="refresh_tech")`.
  - Call `explore_project(action="guidance")` to verify active project capabilities and rules.
- **Code lookup**: if a `codegraph_explore` tool is available, call it before grep or reading files to find or understand code. Fall back to normal tools if it reports the project is not indexed.

---

## 4. MCP Tools & Resources Quick Reference

### Tools (4 Domain Dispatchers)
- `track_intent`: Intent declaration, decision logging, commit reconciliation, project init.
- `manage_reviews`: Session briefings, due spaced-reviews (SM-2), review grading, snoozing.
- `manage_knowledge`: Item registration, catalog listing, readiness metrics, explain-back defense.
- `explore_project`: Codebase tours, tech detection, verified insights, profile setup, and guidance.

### Resources
- `learnloop://instructions/current`: Authoritative agent guidance (this document).
- `learnloop://project/current/briefing`: Current session briefing markdown.
- `learnloop://project/current/due`: Spaced review items due today.
- `learnloop://project/current/knowledge`: Catalog of registered knowledge items.
- `learnloop://project/current/concepts`: Generated concepts log markdown.
- `learnloop://project/current/queue`: Pending commit queue items.
"""


# Sent to the host in the MCP `initialize` result (`instructions`). Many hosts add it to the model's
# context automatically, so it reaches agents even when no rules file could be installed for their
# editor. Keep it short: it is paid for in tokens on every session. The full text lives in
# CANONICAL_GUIDANCE_MARKDOWN (resource `learnloop://instructions/current`).
SERVER_INSTRUCTIONS = f"""LearnLoop pairs you with a learner who must be able to defend their codebase.
- Before meaningful work: track_intent(action="start_session", summary="...", files=[...]).
- When choosing between real technical alternatives: track_intent(action="log_decision", choice="...", alternatives=[...], tradeoffs="...").
- After creating a component or fixing a subtle bug: manage_knowledge(action="register", key="...", title="...", kind="...", band="...", files=[...], summary="...").
- Tours, reviews and interviews: use the LearnLoop prompts or explore_project / manage_reviews; never invent a parallel protocol.
- Never grade an explain-back without a stored learner answer (prompt, then answer, then explain). One concept per question.
- Claims from outside this repo (e.g. third-party SLAs) never drive scores.
- If a codegraph_explore tool is available, call it before grep or reading files to find or understand code; fall back to normal tools if it reports the project is not indexed.
Full guide: resource {GUIDANCE_RESOURCE_URI} or explore_project(action="guidance")."""


def get_canonical_guidance_markdown() -> str:
    """Return the complete canonical agent guidance in Markdown format."""
    return CANONICAL_GUIDANCE_MARKDOWN.strip()


def build_status_and_guidance_payload(
    project_id: str,
    project_name: str,
    repo_path: str,
    is_fallback: bool = False,
    fallback_reason: str | None = None,
) -> dict[str, Any]:
    """Build a verifiable discovery payload listing active project, capabilities, and guidance."""
    return {
        "active_project": {
            "id": project_id,
            "name": project_name,
            "repo_path": repo_path,
            "fallback": is_fallback,
            "fallback_reason": fallback_reason,
        },
        "capabilities": {
            "dispatchers": [
                "track_intent",
                "manage_reviews",
                "manage_knowledge",
                "explore_project",
            ],
            "prompts": ["tour", "catch-up", "review", "interview", "did-you-know"],
            "resources": [
                "learnloop://instructions/current",
                "learnloop://project/current/briefing",
                "learnloop://project/current/due",
                "learnloop://project/current/knowledge",
                "learnloop://project/current/concepts",
                "learnloop://project/current/queue",
            ],
        },
        "guidance": {
            "version": GUIDANCE_VERSION,
            "last_updated": GUIDANCE_LAST_UPDATED,
            "source": GUIDANCE_RESOURCE_URI,
            "rule_precedence": [
                "1. Core verification invariants in learnloop://instructions/current (Highest: answer-first, rubric consistency, git outcomes)",
                "2. Project-specific AGENTS.md / GEMINI.md / .learn/rules (Intermediate: project tech stack and conventions)",
                "3. General LLM default behavior (Lowest)",
            ],
            "workflows": {
                "session_start": "Check briefing via manage_reviews(action='briefing') or read learnloop://project/current/briefing.",
                "coding": "Declare intent before work: track_intent(action='start_session'). Log alternatives: track_intent(action='log_decision'). Reconcile after commits: track_intent(action='reconcile').",
                "knowledge_capture": "Register created/fixed items: manage_knowledge(action='register').",
                "explain_back": "Strict sequence: manage_knowledge(action='prompt') -> wait for answer -> manage_knowledge(action='answer') -> manage_knowledge(action='explain').",
                "exploration": "explore_project(action='tour') or explore_project(action='guidance').",
            },
            "content": get_canonical_guidance_markdown(),
        },
    }

