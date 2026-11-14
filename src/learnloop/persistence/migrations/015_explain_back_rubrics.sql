-- Migration 015: Explain-back rubrics, agent guardrails, and defensibility
-- Implements explain_attempts table, calibration tracking, structured rubrics,
-- provenance, backfill of historical explanations, and latest_defensibility_view.

CREATE TABLE IF NOT EXISTS explain_attempts (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  item_key TEXT NOT NULL,
  item_id TEXT NOT NULL REFERENCES knowledge_items(id) ON DELETE CASCADE,
  question TEXT NULL,
  learner_answer TEXT NOT NULL,
  confidence INTEGER NULL CHECK (confidence IS NULL OR (confidence BETWEEN 1 AND 5)),
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'graded')),
  submitted_quality INTEGER NULL CHECK (submitted_quality IS NULL OR (submitted_quality BETWEEN 0 AND 5)),
  quality INTEGER NULL CHECK (quality IS NULL OR (quality BETWEEN 0 AND 5)),
  score REAL NULL CHECK (score IS NULL OR (score BETWEEN 0.0 AND 1.0)),
  confidence_gap INTEGER NULL,
  rubric_json TEXT NULL,
  grader TEXT NOT NULL DEFAULT 'agent',
  model_name TEXT NULL,
  mastery_label TEXT NOT NULL DEFAULT 'agent-assessed',
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  graded_at TEXT NULL,

  CHECK (
    (status = 'pending' AND graded_at IS NULL AND quality IS NULL) OR
    (status = 'graded' AND graded_at IS NOT NULL AND quality IS NOT NULL)
  )
);

CREATE INDEX IF NOT EXISTS idx_explain_attempts_project ON explain_attempts(project_id);
CREATE INDEX IF NOT EXISTS idx_explain_attempts_item ON explain_attempts(item_id);
CREATE INDEX IF NOT EXISTS idx_explain_attempts_key ON explain_attempts(project_id, item_key);
CREATE INDEX IF NOT EXISTS idx_explain_attempts_status ON explain_attempts(project_id, status);
CREATE INDEX IF NOT EXISTS idx_explain_attempts_created ON explain_attempts(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_explain_attempts_graded ON explain_attempts(project_id, item_key, graded_at DESC);

-- Backfill pre-existing historical explanations into explain_attempts as legacy unverified rows
-- (Excluded from defensibility view because grader='legacy' and rubric_json IS NULL)
INSERT OR IGNORE INTO explain_attempts (
  id,
  project_id,
  item_key,
  item_id,
  question,
  learner_answer,
  confidence,
  status,
  submitted_quality,
  quality,
  score,
  confidence_gap,
  rubric_json,
  grader,
  model_name,
  mastery_label,
  created_at,
  graded_at
)
SELECT 
  'legacy-' || e.id,
  ki.project_id,
  ki.key,
  e.item_id,
  'Historical explanation',
  e.learner_text,
  e.self_rating,
  'graded',
  CAST(ROUND(e.score * 5) AS INTEGER),
  CAST(ROUND(e.score * 5) AS INTEGER),
  e.score,
  CASE WHEN e.self_rating IS NOT NULL THEN (e.self_rating - CAST(ROUND(e.score * 5) AS INTEGER)) ELSE NULL END,
  NULL,
  'legacy',
  NULL,
  'legacy-unverified',
  e.created_at,
  e.created_at
FROM explanations e
JOIN knowledge_items ki ON e.item_id = ki.id;

-- View presenting the latest verified graded explain-back rubric per knowledge item.
-- Excludes legacy explanations and unrubriced entries: only agent-assessed answers with rubrics count.
CREATE VIEW IF NOT EXISTS latest_defensibility_view AS
SELECT 
  ea.id AS attempt_id,
  ea.project_id,
  ea.item_key,
  ki.title AS item_title,
  ki.band AS item_band,
  ki.status AS item_status,
  ki.depth AS item_depth,
  ea.question,
  ea.learner_answer,
  ea.confidence,
  ea.submitted_quality,
  ea.quality AS effective_quality,
  ea.quality,
  ea.score,
  ea.confidence_gap,
  ea.rubric_json,
  ea.grader,
  ea.model_name,
  ea.mastery_label,
  ea.created_at AS answer_created_at,
  ea.graded_at
FROM explain_attempts ea
JOIN knowledge_items ki ON ea.item_id = ki.id
WHERE ea.status = 'graded'
  AND ea.grader != 'legacy'
  AND ea.rubric_json IS NOT NULL
  AND ea.graded_at = (
    SELECT MAX(ea2.graded_at)
    FROM explain_attempts ea2
    WHERE ea2.project_id = ea.project_id 
      AND ea2.item_key = ea.item_key 
      AND ea2.status = 'graded'
      AND ea2.grader != 'legacy'
      AND ea2.rubric_json IS NOT NULL
  );

INSERT OR IGNORE INTO schema_migrations (version, name) VALUES (15, 'explain_back_rubrics');
