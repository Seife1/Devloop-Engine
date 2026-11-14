"""Explanation prompt generation, depth calculation, rubric evaluation, and defensibility service."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import re
import sqlite3
import uuid
from datetime import datetime
from typing import Any

from learnloop.capture.redaction import redact
from learnloop.domain import clock
from learnloop.domain.errors import NotFoundError, ValidationError

log = logging.getLogger(__name__)

# Technical term patterns for depth calculation
TECHNICAL_PATTERNS = [
    r'\b(?:class|function|method|interface|abstract|async|await|callback)\b',
    r'\b(?:database|query|schema|index|transaction|migration)\b',
    r'\b(?:API|REST|HTTP|endpoint|request|response|middleware)\b',
    r'\b(?:algorithm|complexity|O\([^)]+\)|performance|optimization)\b',
    r'\b(?:pattern|singleton|factory|observer|decorator|strategy)\b',
    r'\b(?:thread|process|concurrent|parallel|synchronize|mutex|lock)\b',
    r'\b(?:cache|buffer|queue|stack|heap|pointer|reference)\b',
    r'\b(?:authentication|authorization|permission|security|encrypt)\b',
    r'\b(?:component|module|package|dependency|import|export)\b',
    r'\b(?:state|props|hook|reducer|action|dispatch)\b',
]

# Decision rationale indicators
RATIONALE_PATTERNS = [
    r'\b(?:because|since|as|therefore|thus|hence|so that)\b',
    r'\b(?:in order to|to ensure|to prevent|to avoid|to enable)\b',
    r'\b(?:the reason|the goal|the purpose|the benefit)\b',
    r'\b(?:decided|chose|selected|opted for|went with)\b',
]

# Alternative consideration indicators
ALTERNATIVE_PATTERNS = [
    r'\b(?:alternative|instead of|rather than|compared to|versus|vs)\b',
    r'\b(?:could have|might have|considered|evaluated|weighed)\b',
    r'\b(?:tradeoff|trade-off|compromise|balance)\b',
    r'\b(?:another option|other approach|different way)\b',
    r'\b(?:pros and cons|advantages|disadvantages|drawbacks)\b',
]


def check_explain_schema_version(conn: sqlite3.Connection) -> None:
    """Verify that explain_attempts has modern schema (migration 016+ with key_points_json).

    Refuses with an actionable error if the database schema is outdated.
    """
    rows = conn.execute("PRAGMA table_info(explain_attempts)").fetchall()
    if not rows:
        raise ValidationError(
            "Schema behind: table 'explain_attempts' does not exist. Restart your MCP client / IDE or run 'learnloop serve' to apply latest migrations."
        )
    col_names = {r[1] for r in rows}
    if "key_points_json" not in col_names:
        raise ValidationError(
            "Schema behind: 'explain_attempts' is missing required column 'key_points_json'. "
            "Restart your MCP client / IDE or run 'learnloop serve' to apply migration 016."
        )


def generate_explanation_prompt(
    item_key: str,
    item_title: str,
    item_kind: str,
    item_band: str,
    tracked_files: list[str],
    code_context: str | None = None,
    max_context_lines: int = 50,
) -> dict[str, Any]:
    """Generate explanation prompt for a knowledge item.
    
    Args:
        item_key: Unique key for the knowledge item
        item_title: Title of the knowledge item
        item_kind: Kind of item (component, decision, concept, or bugfix)
        item_band: Complexity band (basic, intermediate, advanced)
        tracked_files: List of file paths tracked by this item
        code_context: Optional code snippet context (max 50 lines)
        max_context_lines: Maximum lines of code context to include
        
    Returns:
        dict with prompt text, questions, and metadata
    """
    # Generate depth-appropriate questions based on band
    questions = _generate_questions(item_kind, item_band, item_title)
    
    # Build the prompt
    prompt_parts = [
        f"**Explain: {item_title}**",
        "",
        "Now that you've implemented this, explain what you learned:",
        "",
    ]
    
    # Add code context if provided
    if code_context:
        # Limit to max_context_lines
        lines = code_context.strip().split('\n')
        if len(lines) > max_context_lines:
            lines = lines[:max_context_lines]
            context = '\n'.join(lines)
            context += f"\n... ({len(code_context.split('\n')) - max_context_lines} more lines)"
        else:
            context = '\n'.join(lines)
            
        prompt_parts.extend([
            "**Context:**",
            "```",
            context,
            "```",
            "",
        ])
    
    # Add file references
    if tracked_files:
        prompt_parts.append("**Files involved:**")
        for file_path in tracked_files[:5]:  # Limit to 5 files
            prompt_parts.append(f"- `{file_path}`")
        if len(tracked_files) > 5:
            prompt_parts.append(f"- ... and {len(tracked_files) - 5} more")
        prompt_parts.append("")
    
    # Add questions
    prompt_parts.append("**Questions to guide your explanation:**")
    for i, question in enumerate(questions, 1):
        prompt_parts.append(f"{i}. {question}")
    
    prompt_parts.extend([
        "",
        "**Self-rating:** On a scale of 1-5, how confident do you feel about this?",
        "- 1 = Still confused",
        "- 2 = Shaky understanding",
        "- 3 = Decent grasp",
        "- 4 = Confident",
        "- 5 = Could teach it",
    ])
    
    prompt_text = '\n'.join(prompt_parts)
    
    return {
        "prompt": prompt_text,
        "item_key": item_key,
        "questions": questions,
        "question_count": len(questions),
        "includes_code_context": code_context is not None,
    }


def _generate_questions(item_kind: str, item_band: str, item_title: str) -> list[str]:
    """Generate depth-appropriate questions based on item characteristics.
    
    Args:
        item_kind: Kind of item (component, decision, concept, bugfix)
        item_band: Complexity band (basic, intermediate, advanced)
        item_title: Title to customize questions
        
    Returns:
        List of 2-4 open-ended questions
    """
    questions = []
    
    # Base questions by kind
    if item_kind == "component":
        questions.append(f"What does {item_title} do and why is it needed?")
        questions.append("How does it interact with other parts of the system?")
    elif item_kind == "decision":
        questions.append(f"What problem does this decision solve?")
        questions.append("What alternatives did you consider?")
    elif item_kind == "bugfix":
        questions.append("What was causing the bug?")
        questions.append("How does your fix address the root cause?")
    else:  # concept
        questions.append(f"Explain {item_title} in your own words.")
        questions.append("Why is this concept important here?")
    
    # Add depth-appropriate questions
    if item_band == "intermediate":
        questions.append("What tradeoffs or limitations should you be aware of?")
    elif item_band == "advanced":
        questions.append("What edge cases or failure modes need consideration?")
        if item_kind == "component":
            questions.append("How would you test or debug this if something goes wrong?")
    
    # Limit to 4 questions max
    return questions[:4]


def calculate_explanation_depth(explanation_text: str) -> float:
    """Calculate explanation depth score based on content analysis.
    
    Analyzes explanation text for:
    - Technical term usage
    - Decision rationale statements
    - Alternative consideration
    
    Args:
        explanation_text: The learner's explanation text
        
    Returns:
        Float score between 0.0 (superficial) and 1.0 (deep)
    """
    if not explanation_text or not explanation_text.strip():
        return 0.0
    
    text = explanation_text.lower()
    word_count = len(text.split())
    
    # Minimum length requirement
    if word_count < 20:
        return 0.1
    
    # Count technical terms (weighted 40%)
    technical_count = 0
    for pattern in TECHNICAL_PATTERNS:
        technical_count += len(re.findall(pattern, text, re.IGNORECASE))
    technical_score = min(1.0, technical_count / 5.0)  # Normalize to 0-1
    
    # Count decision rationale statements (weighted 30%)
    rationale_count = 0
    for pattern in RATIONALE_PATTERNS:
        rationale_count += len(re.findall(pattern, text, re.IGNORECASE))
    rationale_score = min(1.0, rationale_count / 3.0)  # Normalize to 0-1
    
    # Count alternative considerations (weighted 20%)
    alternative_count = 0
    for pattern in ALTERNATIVE_PATTERNS:
        alternative_count += len(re.findall(pattern, text, re.IGNORECASE))
    alternative_score = min(1.0, alternative_count / 2.0)  # Normalize to 0-1
    
    # Length bonus (weighted 10%)
    # Reward substantial explanations (100+ words)
    length_score = min(1.0, word_count / 100.0)
    
    # Weighted combination
    depth_score = (
        technical_score * 0.4 +
        rationale_score * 0.3 +
        alternative_score * 0.2 +
        length_score * 0.1
    )
    
    # Ensure result is in valid range
    return max(0.0, min(1.0, depth_score))


def generate_quality_feedback(depth_score: float, self_rating: int | None = None) -> dict[str, Any]:
    """Generate feedback for low-quality explanations.
    
    Args:
        depth_score: Calculated depth score (0.0-1.0)
        self_rating: Optional self-rating (1-5)
        
    Returns:
        dict with feedback message and suggestions
    """
    if depth_score >= 0.4:
        return {
            "needs_improvement": False,
            "message": None,
            "suggestions": [],
        }
    
    suggestions = []
    message_parts = ["Your explanation could be deeper. Consider:"]
    
    # Provide specific guidance based on what's missing
    if depth_score < 0.2:
        suggestions.append("Add more technical details about how it works")
        suggestions.append("Explain the reasoning behind your decisions")
        suggestions.append("Describe what alternatives you considered")
        message_parts.append("This explanation is quite brief. Try to be more specific about what you learned.")
    elif depth_score < 0.4:
        suggestions.append("Include more reasoning about why you made certain choices")
        suggestions.append("Discuss tradeoffs or alternatives you considered")
        suggestions.append("Add more technical terminology to show your understanding")
        message_parts.append("Good start! Try adding more depth about the reasoning and alternatives.")
    
    # Add self-rating mismatch warning
    if self_rating and self_rating >= 4 and depth_score < 0.3:
        message_parts.append(
            "\n**Note:** Your self-rating is high but your explanation is brief. "
            "Take a moment to articulate what makes you confident."
        )
    
    return {
        "needs_improvement": True,
        "message": "\n".join(message_parts),
        "suggestions": suggestions,
        "depth_score": depth_score,
    }


def compute_min_key_points(num_files: int) -> int:
    """Compute required minimum number of key points based on item file count."""
    if num_files <= 1:
        return 2
    elif num_files == 2:
        return 3
    else:
        return min(6, 2 + num_files)


def validate_key_points_structure(
    key_points: list[Any],
    allowed_files: set[str],
    allowed_basenames: set[str],
    baseline_commit: str | None,
    item_key: str,
    num_files: int,
) -> list[dict[str, Any]]:
    """Validate that key points meet scaling minimum, have evidence/refs, and do not all cite only baseline commit."""
    if not isinstance(key_points, list):
        raise ValidationError(
            "Field 'key_points' failed: must be a list of key point dicts. "
            "Example: [{'point': 'Token check', 'ref': 'auth.py', 'evidence': 'Validates JWT signature'}]"
        )

    min_pts = compute_min_key_points(num_files)
    if len(key_points) < min_pts:
        raise ValidationError(
            f"Field 'key_points' failed: Item {item_key!r} with {num_files} files requires at least {min_pts} key points, "
            f"got {len(key_points)}. Send at least {min_pts} key points referencing tracked files."
        )

    allowed_refs = set(allowed_files) | allowed_basenames
    if baseline_commit:
        allowed_refs.add(baseline_commit)
        allowed_refs.add(baseline_commit[:7])

    normalized_points = []
    refs_cited = []

    for pt in key_points:
        if isinstance(pt, dict):
            pt_name = pt.get("point") or pt.get("name")
            pt_ref = pt.get("ref") or pt.get("file") or pt.get("commit")
            pt_ev = pt.get("evidence") or pt.get("note")
        elif isinstance(pt, str):
            pt_name = pt
            pt_ref = None
            pt_ev = None
        else:
            raise ValidationError(
                f"Field 'key_points' failed: Invalid key point in rubric: {type(pt).__name__}. "
                "Each point must be a dict with 'point', 'ref', and 'evidence'."
            )

        if not pt_name or not str(pt_name).strip():
            raise ValidationError("Field 'key_points' failed: Each key point must have a non-empty name/description ('point').")

        norm_ref = None
        if pt_ref:
            norm_ref = str(pt_ref).replace("\\", "/").strip()
            if (
                norm_ref not in allowed_refs
                and Path(norm_ref).name not in allowed_basenames
                and not any(f.endswith(norm_ref) or norm_ref.endswith(f) for f in allowed_files)
            ):
                raise ValidationError(
                    f"Field 'key_points' failed: Point {pt_name!r} ref {pt_ref!r} is not a valid tracked file or baseline commit for item {item_key!r}. "
                    f"Allowed refs: {sorted(list(allowed_refs))}."
                )
            refs_cited.append(norm_ref)

        normalized_points.append({
            "point": str(pt_name).strip(),
            "ref": norm_ref,
            "evidence": str(pt_ev).strip() if pt_ev else None,
        })

    # Citing only the baseline commit on every point must fail
    if refs_cited and baseline_commit:
        commit_variants = {baseline_commit, baseline_commit[:7]}
        if all(r in commit_variants for r in refs_cited):
            raise ValidationError(
                "Field 'key_points' failed: Citing only the baseline commit on every point is not allowed; "
                f"key points must reference tracked files (e.g. {sorted(list(allowed_files))[:2]})."
            )

    return normalized_points


def create_pending_attempt(
    conn: sqlite3.Connection,
    project_id: str,
    key: str,
    key_points: list[Any],
    question: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fix rubric key points BEFORE the user answers (stored with the pending attempt)."""
    check_explain_schema_version(conn)
    item = conn.execute(
        "SELECT * FROM knowledge_items WHERE project_id=? AND key=?", (project_id, key.strip())
    ).fetchone()
    if not item:
        raise NotFoundError(f"Knowledge item with key {key!r} not found in project {project_id!r}.")

    item_id = item["id"]
    item_files_rows = conn.execute("SELECT path FROM item_files WHERE item_id=?", (item_id,)).fetchall()
    allowed_files = {r["path"].replace("\\", "/").strip() for r in item_files_rows}
    allowed_basenames = {Path(p).name for p in allowed_files}

    norm_pts = validate_key_points_structure(
        key_points,
        allowed_files=allowed_files,
        allowed_basenames=allowed_basenames,
        baseline_commit=item["baseline_commit"],
        item_key=item["key"],
        num_files=len(allowed_files),
    )

    attempt_id = f"exp_{uuid.uuid4().hex[:12]}"
    now_s = clock.iso(now or clock.utcnow())
    redacted_question = redact(question.strip()) if question else None
    key_points_json = json.dumps(norm_pts)

    conn.execute(
        "INSERT INTO explain_attempts "
        "(id, project_id, item_key, item_id, question, learner_answer, key_points_json, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, NULL, ?, 'pending', ?)",
        (attempt_id, project_id, item["key"], item_id, redacted_question, key_points_json, now_s),
    )
    conn.commit()

    return {
        "attempt_id": attempt_id,
        "project_id": project_id,
        "item_key": item["key"],
        "item_title": item["title"],
        "key_points": [p["point"] for p in norm_pts],
        "status": "pending",
        "message": "Key points fixed before learner answers. Prompt learner and record answer with action='answer'.",
    }


def record_answer(
    conn: sqlite3.Connection,
    project_id: str,
    key: str,
    learner_text: str,
    question: str | None = None,
    confidence: int | None = None,
    key_points: list[Any] | None = None,
    attempt_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Store learner's explain-back answer before grading (answer first, reveal later)."""
    check_explain_schema_version(conn)
    cleaned_text = learner_text.strip() if learner_text else ""
    if not cleaned_text:
        raise ValidationError(
            "Field 'learner_text' failed: cannot be empty. "
            "Send the learner's explanation text verbatim as provided in editor chat."
        )

    if confidence is not None and not (1 <= confidence <= 5):
        raise ValidationError(
            f"Field 'confidence' failed: must be an integer between 1 and 5 (learner self-rating), got {confidence}."
        )

    item = conn.execute(
        "SELECT * FROM knowledge_items WHERE project_id=? AND key=?", (project_id, key.strip())
    ).fetchone()
    if not item:
        raise NotFoundError(
            f"Field 'key' failed: Knowledge item with key {key!r} not found in project {project_id!r}. "
            "Call manage_knowledge(action='list') or manage_reviews(action='due') to view valid items."
        )

    item_id = item["id"]
    tracked_files = [
        row["path"] for row in conn.execute("SELECT path FROM item_files WHERE item_id=?", (item_id,)).fetchall()
    ]
    allowed_files = {p.replace("\\", "/").strip() for p in tracked_files}
    allowed_basenames = {Path(p).name for p in allowed_files}

    now_s = clock.iso(now or clock.utcnow())
    redacted_answer = redact(cleaned_text)
    redacted_question = redact(question.strip()) if question else None

    # Check if there is an existing pending attempt
    existing_attempt = None
    if attempt_id:
        existing_attempt = conn.execute(
            "SELECT * FROM explain_attempts WHERE id=? AND project_id=? AND status='pending'",
            (attempt_id.strip(), project_id),
        ).fetchone()
    if not existing_attempt:
        existing_attempt = conn.execute(
            "SELECT * FROM explain_attempts WHERE project_id=? AND item_key=? AND status='pending' "
            "ORDER BY created_at DESC LIMIT 1",
            (project_id, key.strip()),
        ).fetchone()

    if existing_attempt:
        target_attempt_id = existing_attempt["id"]
        key_points_json = existing_attempt["key_points_json"]
        if key_points and not key_points_json:
            norm_pts = validate_key_points_structure(
                key_points,
                allowed_files=allowed_files,
                allowed_basenames=allowed_basenames,
                baseline_commit=item["baseline_commit"],
                item_key=item["key"],
                num_files=len(allowed_files),
            )
            key_points_json = json.dumps(norm_pts)

        conn.execute(
            "UPDATE explain_attempts SET learner_answer=?, confidence=?, question=COALESCE(?, question), "
            "key_points_json=COALESCE(?, key_points_json) WHERE id=?",
            (redacted_answer, confidence, redacted_question, key_points_json, target_attempt_id),
        )
        conn.commit()
    else:
        target_attempt_id = f"exp_{uuid.uuid4().hex[:12]}"
        key_points_json = None
        if key_points:
            norm_pts = validate_key_points_structure(
                key_points,
                allowed_files=allowed_files,
                allowed_basenames=allowed_basenames,
                baseline_commit=item["baseline_commit"],
                item_key=item["key"],
                num_files=len(allowed_files),
            )
            key_points_json = json.dumps(norm_pts)
        else:
            # Baseline key points derived from tracked files to fix points before grading
            derived_pts = [
                {"point": f"Architectural role of {Path(f).name}", "ref": f}
                for f in (tracked_files[:compute_min_key_points(len(tracked_files))] if tracked_files else ["core"])
            ]
            while len(derived_pts) < compute_min_key_points(len(tracked_files)):
                derived_pts.append({
                    "point": f"System integration point {len(derived_pts) + 1}",
                    "ref": tracked_files[0] if tracked_files else "core",
                })
            key_points_json = json.dumps(derived_pts)

        conn.execute(
            "INSERT INTO explain_attempts "
            "(id, project_id, item_key, item_id, question, learner_answer, confidence, key_points_json, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
            (target_attempt_id, project_id, item["key"], item_id, redacted_question, redacted_answer, confidence, key_points_json, now_s),
        )
        conn.commit()

    return {
        "attempt_id": target_attempt_id,
        "project_id": project_id,
        "item_key": item["key"],
        "item_title": item["title"],
        "confidence": confidence,
        "status": "pending",
        "message": (
            "Answer recorded. Agent must now evaluate ground truth from repo diffs/files "
            "and grade with action='explain' and structured rubric."
        ),
        "ground_truth_context": {
            "tracked_files": tracked_files,
            "baseline_commit": item["baseline_commit"],
        },
    }


def grade_attempt(
    conn: sqlite3.Connection,
    project_id: str,
    attempt_id: str | None = None,
    key: str | None = None,
    rubric: dict[str, Any] | str | None = None,
    quality: int | None = None,
    score: float | None = None,
    model_name: str | None = None,
    grader: str = "agent",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Grade a previously recorded explain-back attempt with structured rubric and guardrails."""
    check_explain_schema_version(conn)
    # 1. Resolve stored attempt (Answer first, reveal later guardrail)
    attempt = None
    if attempt_id:
        attempt = conn.execute(
            "SELECT * FROM explain_attempts WHERE id=? AND project_id=?", (attempt_id.strip(), project_id)
        ).fetchone()
    elif key:
        attempt = conn.execute(
            "SELECT * FROM explain_attempts WHERE project_id=? AND item_key=? AND status='pending' "
            "ORDER BY created_at DESC LIMIT 1",
            (project_id, key.strip()),
        ).fetchone()

    if not attempt or not attempt["learner_answer"]:
        raise ValidationError(
            "Cannot grade explain-back: no stored answer found. "
            "The learner's answer must be recorded first (action='answer') before submitting a grade."
        )

    # 2. Parse & Validate Rubric
    if rubric is None:
        raise ValidationError(
            "Field 'rubric' failed: Structured rubric is required for grading explain-back. "
            "Send rubric={'key_points': [...], 'covered_points': [...], 'missed_points': [...], 'evidence_notes': '...'}"
        )

    if isinstance(rubric, str):
        try:
            rubric_dict = json.loads(rubric)
        except Exception as e:
            raise ValidationError(f"Field 'rubric' failed: Invalid rubric JSON: {e}")
    elif isinstance(rubric, dict):
        rubric_dict = rubric
    else:
        raise ValidationError("Field 'rubric' failed: rubric must be a dictionary or JSON string.")

    # Required rubric keys
    for req_key in ("key_points", "covered_points", "missed_points", "evidence_notes"):
        if req_key not in rubric_dict:
            raise ValidationError(
                f"Field 'rubric.{req_key}' failed: Rubric missing required field: {req_key}. "
                "The rubric dictionary must include 'key_points', 'covered_points', 'missed_points', and 'evidence_notes'."
            )

    key_points = rubric_dict.get("key_points")
    if not isinstance(key_points, list) or len(key_points) == 0:
        raise ValidationError("Field 'rubric.key_points' failed: Rubric 'key_points' must be a non-empty list.")

    # 2b. Enforce fixed key points: reject grades that add, remove, or rewrite points
    key_points_raw = attempt["key_points_json"] if "key_points_json" in attempt.keys() else None
    stored_pts_map: dict[str, dict[str, Any]] = {}
    if key_points_raw:
        try:
            stored_pts = json.loads(key_points_raw)
            for sp in stored_pts:
                if isinstance(sp, dict):
                    sp_name = (sp.get("point") or sp.get("name") or "").strip().lower()
                    if sp_name:
                        stored_pts_map[sp_name] = sp
            stored_names = [
                (p if isinstance(p, str) else (p.get("point") or p.get("name") or "")).strip().lower()
                for p in stored_pts
            ]
            submitted_names = [
                (p if isinstance(p, str) else (p.get("point") or p.get("name") or "")).strip().lower()
                for p in key_points
            ]
            if set(stored_names) != set(submitted_names) or len(stored_names) != len(submitted_names):
                raise ValidationError(
                    f"Field 'rubric.key_points' failed: Grading rubric cannot add, remove, or rewrite key points. "
                    f"Points must exactly match the key points fixed before the learner answered. "
                    f"Stored: {stored_names}. Submitted: {submitted_names}."
                )
        except (json.JSONDecodeError, TypeError) as exc:
            log.warning("Could not decode stored key_points_json: %s", exc)
            raise ValidationError(f"Database integrity error: stored key_points_json is corrupted JSON: {exc}")

    covered_points = rubric_dict.get("covered_points")
    if not isinstance(covered_points, list):
        raise ValidationError("Field 'rubric.covered_points' failed: Rubric 'covered_points' must be a list.")

    missed_points = rubric_dict.get("missed_points")
    if not isinstance(missed_points, list):
        raise ValidationError("Field 'rubric.missed_points' failed: Rubric 'missed_points' must be a list.")

    evidence_notes = rubric_dict.get("evidence_notes")
    if not isinstance(evidence_notes, str) or not evidence_notes.strip():
        raise ValidationError("Field 'rubric.evidence_notes' failed: Rubric 'evidence_notes' must be a non-empty string.")

    # 3. Ground truth in code validation
    item = conn.execute("SELECT * FROM knowledge_items WHERE id=?", (attempt["item_id"],)).fetchone()
    if not item:
        raise NotFoundError(f"Field 'attempt_id' failed: Knowledge item with id {attempt['item_id']!r} not found.")

    item_files_rows = conn.execute("SELECT path FROM item_files WHERE item_id=?", (attempt["item_id"],)).fetchall()
    allowed_files = {r["path"].replace("\\", "/").strip() for r in item_files_rows}
    allowed_basenames = {Path(p).name for p in allowed_files}
    allowed_refs = set(allowed_files) | allowed_basenames
    if item["baseline_commit"]:
        allowed_refs.add(item["baseline_commit"])
        allowed_refs.add(item["baseline_commit"][:7])

    # Minimum key points scaled to item's file count
    num_files = len(allowed_files)
    min_points = compute_min_key_points(num_files)
    if len(key_points) < min_points:
        raise ValidationError(
            f"Field 'rubric.key_points' failed: Item {attempt['item_key']!r} with {num_files} files "
            f"requires at least {min_points} key points in rubric, got {len(key_points)}."
        )

    point_evidence = rubric_dict.get("point_evidence") or {}
    points_detail = rubric_dict.get("points") or []
    detail_map = {}
    if isinstance(points_detail, list):
        for p_d in points_detail:
            if isinstance(p_d, dict) and "point" in p_d:
                detail_map[p_d["point"]] = p_d

    MIN_EVIDENCE_LENGTH = 15
    refs_cited = []

    for pt in key_points:
        if isinstance(pt, dict):
            pt_name = pt.get("point") or pt.get("name") or "unnamed"
            pt_ev = pt.get("evidence") or pt.get("note") or rubric_dict.get("evidence_notes")
            pt_ref = pt.get("ref") or pt.get("file") or pt.get("commit") or rubric_dict.get("ref")
        elif isinstance(pt, str):
            pt_name = pt
            lookup = point_evidence.get(pt) or detail_map.get(pt) or {}
            pt_ev = (
                lookup.get("evidence")
                or lookup.get("note")
                or rubric_dict.get("evidence_notes")
            )
            pt_ref = (
                lookup.get("ref")
                or lookup.get("file")
                or lookup.get("commit")
                or rubric_dict.get("ref")
            )
        else:
            raise ValidationError(f"Field 'rubric.key_points' failed: Invalid key point type in rubric: {type(pt)}")

        if not pt_ev or not str(pt_ev).strip():
            raise ValidationError(f"Field 'rubric.point_evidence' failed: Rubric point {pt_name!r} missing evidence note.")

        if len(str(pt_ev).strip()) < MIN_EVIDENCE_LENGTH:
            raise ValidationError(
                f"Field 'rubric.point_evidence' failed: Evidence note for point {pt_name!r} too short "
                f"(minimum {MIN_EVIDENCE_LENGTH} chars required, got {len(str(pt_ev).strip())})."
            )

        if not pt_ref or not str(pt_ref).strip():
            raise ValidationError(
                f"Field 'rubric.point_evidence' failed: Rubric point {pt_name!r} missing file path or commit ref from knowledge item refs. "
                f"Add 'ref': '<tracked_file>' to the rubric dict or per point. Allowed refs: {sorted(list(allowed_refs))}."
            )

        norm_ref = str(pt_ref).replace("\\", "/").strip()
        if (
            norm_ref not in allowed_refs
            and Path(norm_ref).name not in allowed_basenames
            and not any(f.endswith(norm_ref) or norm_ref.endswith(f) for f in allowed_files)
        ):
            raise ValidationError(
                f"Field 'rubric.point_evidence' failed: Rubric point {pt_name!r} ref {pt_ref!r} is not a valid tracked file or baseline commit for item {attempt['item_key']!r}. "
                f"Allowed refs: {sorted(list(allowed_refs))}."
            )
        refs_cited.append(norm_ref)

    # Citing only the baseline commit on every point must fail
    if refs_cited and item["baseline_commit"]:
        commit_variants = {item["baseline_commit"], item["baseline_commit"][:7]}
        if all(r in commit_variants for r in refs_cited):
            raise ValidationError(
                "Field 'rubric' failed: Citing only the baseline commit on every point is not allowed; "
                f"key points must reference tracked files (e.g. {sorted(list(allowed_files))[:2]})."
            )

    # 4. Anti-leniency & quality ceiling computation
    uncovered_key_points = [
        p if isinstance(p, str) else (p.get("point") or p.get("name"))
        for p in key_points
        if (p if isinstance(p, str) else (p.get("point") or p.get("name"))) not in covered_points
    ]
    if uncovered_key_points and not missed_points:
        raise ValidationError(
            f"Field 'rubric.missed_points' failed: Anti-leniency check failed: {len(uncovered_key_points)} key points were not covered, "
            f"but 'missed_points' is empty. You must explicitly name missed points in 'missed_points': {uncovered_key_points}."
        )

    # Quality score resolution (SM-2: 0-5)
    if quality is None and score is not None:
        if not (0.0 <= score <= 1.0):
            raise ValidationError(f"Field 'score' failed: Score must be between 0.0 and 1.0, got {score}")
        submitted_quality = max(0, min(5, round(score * 5)))
    elif quality is not None:
        if not (0 <= quality <= 5):
            raise ValidationError(f"Field 'quality' failed: Quality must be between 0 and 5, got {quality}. Send an integer from 0 to 5.")
        submitted_quality = quality
    else:
        raise ValidationError("Field 'quality' failed: Either quality (0-5) or score (0.0-1.0) must be provided.")

    # Compute quality ceiling from covered/missed/wrong counts
    num_covered = len(covered_points)
    num_missed = len(missed_points)
    wrong_points = rubric_dict.get("wrong_points") or []
    if not isinstance(wrong_points, list):
        wrong_points = []
    num_wrong = len(wrong_points)
    total_rubric_points = max(1, num_covered + num_missed + num_wrong)

    if num_covered == 0:
        rubric_ceiling = 0
    else:
        ratio = num_covered / total_rubric_points
        rubric_ceiling = int(round(ratio * 5))
        if num_wrong > 0:
            rubric_ceiling = min(rubric_ceiling, 2)
        if num_missed > 0:
            rubric_ceiling = min(rubric_ceiling, 4)

    # Clamp submitted quality to rubric ceiling
    effective_quality = min(submitted_quality, rubric_ceiling)
    effective_score = effective_quality / 5.0

    # 5. Calibration gap calculation
    conf = attempt["confidence"]
    confidence_gap = (conf - effective_quality) if conf is not None else None
    if confidence_gap is not None:
        if confidence_gap > 1:
            calibration_interpretation = "overconfident"
        elif confidence_gap < -1:
            calibration_interpretation = "underconfident"
        else:
            calibration_interpretation = "calibrated"
    else:
        calibration_interpretation = "uncalibrated"

    now_s = clock.iso(now or clock.utcnow())
    rubric_json = json.dumps(rubric_dict)
    provenance_grader = grader or "agent"
    mastery_label = "agent-assessed"
    formatted_model_name = f"{model_name} (self-reported)" if model_name else "unspecified (self-reported)"

    # 6. Update explain_attempts with both submitted and effective quality
    conn.execute(
        "UPDATE explain_attempts SET "
        "status='graded', submitted_quality=?, quality=?, score=?, confidence_gap=?, rubric_json=?, "
        "grader=?, model_name=?, mastery_label=?, graded_at=? "
        "WHERE id=?",
        (
            submitted_quality,
            effective_quality,
            effective_score,
            confidence_gap,
            rubric_json,
            provenance_grader,
            formatted_model_name,
            mastery_label,
            now_s,
            attempt["id"],
        ),
    )

    # 7. Update knowledge item status & depth
    new_status = "explained" if effective_quality >= 4 else "shaky"
    curr_depth = int(item["depth"])
    new_depth = min(5, curr_depth + (1 if effective_quality >= 4 else 0))
    conn.execute(
        "UPDATE knowledge_items SET status=?, depth=?, updated_at=? WHERE id=?",
        (new_status, new_depth, now_s, item["id"]),
    )

    conn.commit()

    # 8. Compute stored points covered vs missed for grounded agent feedback
    key_points_raw = attempt["key_points_json"] if "key_points_json" in attempt.keys() else None
    stored_points_list: list[str] = []
    if key_points_raw:
        try:
            stored_raw = json.loads(key_points_raw)
            stored_points_list = [
                (p if isinstance(p, str) else (p.get("point") or p.get("name") or "")).strip()
                for p in stored_raw
            ]
        except Exception as exc:
            log.warning("Could not parse stored key_points_raw for feedback: %s", exc)
            stored_points_list = [
                (p if isinstance(p, str) else (p.get("point") or p.get("name") or "")).strip()
                for p in key_points
            ]
    else:
        stored_points_list = [
            (p if isinstance(p, str) else (p.get("point") or p.get("name") or "")).strip()
            for p in key_points
        ]

    covered_names_set = {
        (p if isinstance(p, str) else (p.get("point") or p.get("name") or "")).strip().lower()
        for p in covered_points
    }
    covered_stored = [p for p in stored_points_list if p.lower() in covered_names_set]
    missed_stored = [p for p in stored_points_list if p.lower() not in covered_names_set]

    return {
        "attempt_id": attempt["id"],
        "item_key": attempt["item_key"],
        "status": "graded",
        "submitted_quality": submitted_quality,
        "quality": effective_quality,
        "effective_quality": effective_quality,
        "score": effective_score,
        "rubric_ceiling": rubric_ceiling,
        "calibration": {
            "confidence": conf,
            "quality": effective_quality,
            "gap": confidence_gap,
            "interpretation": calibration_interpretation,
        },
        "rubric": rubric_dict,
        "stored_points": stored_points_list,
        "covered_stored_points": covered_stored,
        "missed_stored_points": missed_stored,
        "stored_points_summary": {
            "total": len(stored_points_list),
            "covered_count": len(covered_stored),
            "missed_count": len(missed_stored),
            "covered": covered_stored,
            "missed": missed_stored,
        },
        "feedback_guidance": (
            f"Deliver feedback based strictly on stored rubric points. "
            f"Covered ({len(covered_stored)}/{len(stored_points_list)}): {covered_stored}. "
            f"Missed ({len(missed_stored)}/{len(stored_points_list)}): {missed_stored}."
        ),
        "grader": provenance_grader,
        "model_name": formatted_model_name,
        "mastery_label": mastery_label,
        "item_status": new_status,
        "item_depth": new_depth,
        "graded_at": now_s,
    }


def get_defensibility(
    conn: sqlite3.Connection,
    project_id: str,
    key: str | None = None,
) -> list[dict[str, Any]]:
    """Retrieve verified defensibility proof (latest graded rubric per knowledge item)."""
    check_explain_schema_version(conn)
    query = "SELECT * FROM latest_defensibility_view WHERE project_id=?"
    params: list[Any] = [project_id]
    if key:
        query += " AND item_key=?"
        params.append(key.strip())
    query += " ORDER BY graded_at DESC"

    rows = conn.execute(query, params).fetchall()
    results = []
    for r in rows:
        d = dict(r)
        if d.get("rubric_json"):
            try:
                d["rubric"] = json.loads(d["rubric_json"])
            except Exception as exc:
                log.warning("Could not parse rubric_json for defensibility row %s: %s", d.get("attempt_id"), exc)
                d["rubric"] = None
        results.append(d)
    return results

