from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from learnloop.services.briefing_service import BRIEFING_PROTOCOL
from learnloop.services.review_service import REVIEW_PROTOCOL
from learnloop.services.tour_service import TOUR_PROTOCOL

INTERVIEW_PROTOCOL = """\
Mock Technical Interview & Explain-Back Protocol:

Follow this EXACT call order and parameter sequence without trial and error:

Step 1: Select Topic & Review Diff
- Call manage_reviews(action="due") or manage_knowledge(action="list") to select a knowledge item 'key'.
- Inspect the git diff and tracked files for that item.

Step 2: Derive Key Points & Fix Attempt (BEFORE Asking)
- Derive key points from the diff/files (each with 'point' name, 'ref' to a tracked file, and 'evidence' note).
- Rule (Single Concept): Formulate a single, focused question targeting ONE technical concept. Never ask compound or multi-barrel questions.
- Call manage_knowledge(
    action="prompt",
    key="<item_key>",
    question="<single concept question>",
    key_points=[
      {"point": "<concept requirement 1>", "ref": "<tracked_file_path>", "evidence": "<expected code behavior>"},
      {"point": "<concept requirement 2>", "ref": "<tracked_file_path>", "evidence": "<expected code behavior>"}
    ]
  )
- This fixes the rubric key points before the learner sees the question and returns an 'attempt_id'.

Step 3: Ask ONE Question & STOP (Answer-First Guardrail)
- Ask the learner the single question in chat.
- Crucial: Call NO tools. STOP and WAIT for the learner to type their response in chat.
- Do NOT answer the question yourself, provide hints, or reveal the rubric points.

Step 4: Record Answer Verbatim
- When the learner replies, call:
  manage_knowledge(
    action="answer",
    key="<item_key>",
    attempt_id="<attempt_id>",
    learner_text="<exact user response text verbatim>",
    confidence=<1-5 self-rating if provided, or omit>
  )

Step 5: Grade Each Stored Point Against Code Evidence
- Evaluate the answer against the EXACT stored key points.
- Rule (Third-Party System Claims): Claims about third-party systems or external services (e.g. Meta SLAs, AWS guarantees) must be labeled "general knowledge, not from this repo", and must NEVER drive the score. The score must be driven solely by code verified in this repository.
- Anti-Leniency Rule: Name all points that were incomplete or absent in 'missed_points'. Never grant top quality (4 or 5) for vague answers or superficial summaries.
- Call manage_knowledge(
    action="explain",
    key="<item_key>",
    attempt_id="<attempt_id>",
    quality=<0 to 5 SM-2 integer grade>,
    rubric={
      "key_points": ["<stored point 1>", "<stored point 2>", ...],
      "covered_points": ["<stored points learner addressed correctly>"],
      "missed_points": ["<stored points learner missed or had wrong>"],
      "evidence_notes": "<code evidence verifying the grade from tracked files (min 15 chars)>",
      "ref": "<tracked_file_path from item>"
    }
  )

Step 6: Finish with Feedback
- Deliver concise, actionable feedback based strictly on the stored points.
- The grade response returns 'covered_stored_points' and 'missed_stored_points'; quote these stored points directly. Never invent new criteria after seeing the answer.
"""


DID_YOU_KNOW_PROTOCOL = """\
Did You Know Fact Protocol:
Trigger: Whenever the user updates the project, scales up, introduces a new technology/library,
refactors, or makes an architectural decision, proactively uncover and record a captivating,
verified insight to spark curiosity and delight ("Aha!" moment).

Focus Areas (Choose what best matches the moment):
1. Living Evolution & Modern Upgrades: Breaking specification changes, modern migrations, and
   deprecations vs new standards (e.g., SSE transport deprecated in favor of Streamable HTTP in MCP).
2. Origin Stories & Computing History: The creator behind the language/tool, why it was built,
   fascinating historical circumstances, or serendipitous accidents (e.g., Guido van Rossum creating
   Python during Christmas 1989 because he was bored; Richard Hipp creating SQLite on a US Navy
   destroyer so damage-control software wouldn't crash when Oracle network sockets failed).
3. Pop Culture, Media & Lore Crossovers: Real-world hacker lore, seminal articles, iconic movies
   (Mr. Robot, WarGames, The Matrix), anime (Ghost in the Shell, Lain), or literature (The Cuckoo's
   Egg, Cryptonomicon) connected to the technical domain (cybersecurity, cryptography, systems, AI).
4. Developer Context Match: Welcoming historical sparks for new languages/beginners, deep
   architectural insights for complex refactors.

Verification & Recording Rules:
1. Identify the relevant technology, architectural concept, or cultural domain in the project.
2. Using your OWN web tools, retrieve and verify an official documentation page, RFC, historical
   archive, or authoritative source.
3. Formulate the insight in your own engaging words (maximum 300 characters). Never invent or guess URLs.
4. Call explore_project(
     action="add_fact",
     topic=...,
     fact=...,
     source_url=...,
     source_title=...,
     retrieved_at=...,
     technology=...
   ).
   The source_url must strictly use HTTPS with a valid domain host (no userinfo,
   not localhost or IP literals).\
"""



def render_interview_prompt(project_id: str = "") -> str:
    args = f"project_id={project_id!r}" if project_id else ""
    return (
        f"Conduct a mock technical interview based on project knowledge items.\n"
        f"Follow the exact call order below:\n"
        f"1. Call manage_reviews(action='due', {args}) or manage_knowledge(action='list', {args}) to choose an item.\n"
        f"2. Derive key points from the diff and call manage_knowledge(action='prompt', key=..., question=..., key_points=[...]) to fix rubric points before asking.\n"
        f"3. Ask ONE focused question (one concept, no compound questions) in chat, then STOP and WAIT.\n"
        f"4. Call manage_knowledge(action='answer', key=..., attempt_id=..., learner_text=...) with user's answer verbatim.\n"
        f"5. Call manage_knowledge(action='explain', key=..., attempt_id=..., quality=..., rubric=...) to grade each stored point.\n"
        f"6. Provide feedback using the covered/missed stored points returned in the grade response.\n\n"
        f"{INTERVIEW_PROTOCOL}"
    )


def interview(project_id: str = "") -> str:
    """Helper returning the interview prompt text."""
    return render_interview_prompt(project_id=project_id)


def register(mcp: FastMCP) -> None:
    @mcp.prompt(name="tour", description="Start an interactive tour of the project from basics to advanced")
    def tour(project_id: str = "") -> str:
        call = f"explore_project(action='tour', project_id={project_id!r})" if project_id else "explore_project(action='tour')"
        return (
            f"Run an interactive project tour. First call {call}, then follow its `protocol` exactly.\n\n"
            f"{TOUR_PROTOCOL}"
        )

    @mcp.prompt(name="catch-up", description="Deliver a quick session-start briefing on what changed")
    def catch_up(project_id: str = "") -> str:
        call = f"manage_reviews(action='briefing', project_id={project_id!r})" if project_id else "manage_reviews(action='briefing')"
        return (
            f"Run a LearnLoop session catch-up briefing. First call {call},\n"
            f"then follow its `protocol` exactly.\n\n"
            f"{BRIEFING_PROTOCOL}"
        )

    @mcp.prompt(name="review", description="Run today's spaced repetition review of knowledge items")
    def review(project_id: str = "") -> str:
        call = f"manage_reviews(action='due', project_id={project_id!r})" if project_id else "manage_reviews(action='due')"
        return (
            f"Run a LearnLoop spaced review session. First call {call}, then follow its `protocol` exactly.\n"
            f"For each item reviewed, record the score and explanation using manage_reviews(action='record', ...).\n\n"
            f"{REVIEW_PROTOCOL}"
        )

    @mcp.prompt(name="interview", description="Mock technical interview based on project knowledge items")
    def interview_prompt(project_id: str = "") -> str:
        return render_interview_prompt(project_id=project_id)

    @mcp.prompt(
        name="did-you-know",
        description="Discover and record a captivating, verified insight (modern specs, origin lore, pop-culture/media crossovers)",
    )
    def did_you_know(project_id: str = "") -> str:
        call = f"explore_project(action='refresh_tech', project_id={project_id!r})" if project_id else "explore_project(action='refresh_tech')"
        return (
            f"Discover and record an engaging, verified insight (living evolution, origin lore, or cultural crossovers).\n"
            f"First check project technologies with {call} or manage_knowledge(action='list').\n\n"
            f"{DID_YOU_KNOW_PROTOCOL}"
        )
