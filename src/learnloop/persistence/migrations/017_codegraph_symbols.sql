-- Migration 017: Add CodeGraph symbol-level anchoring for knowledge items and commits.
-- Enables AST-level invariant drift detection and blast-radius staleness.

-- Track exact AST symbols anchored to a knowledge concept
CREATE TABLE IF NOT EXISTS item_symbols (
    id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL REFERENCES knowledge_items(id) ON DELETE CASCADE,
    symbol_name TEXT NOT NULL,
    symbol_type TEXT NOT NULL DEFAULT 'unknown',
    file_path TEXT NOT NULL,
    line_start INTEGER,
    line_end INTEGER,
    signature TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_item_symbols_item ON item_symbols(item_id);
CREATE INDEX IF NOT EXISTS idx_item_symbols_name ON item_symbols(symbol_name);
CREATE INDEX IF NOT EXISTS idx_item_symbols_file ON item_symbols(file_path);

-- Track transitive blast radius of commits at symbol level
CREATE TABLE IF NOT EXISTS commit_impacted_symbols (
    sha TEXT NOT NULL,
    project_id TEXT NOT NULL,
    symbol_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    change_type TEXT NOT NULL DEFAULT 'modified',
    PRIMARY KEY (sha, project_id, symbol_name, file_path)
);

-- CodeGraph index metadata (last sync timestamp per project)
CREATE TABLE IF NOT EXISTS codegraph_sync (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    last_synced_at TEXT NOT NULL,
    symbol_count INTEGER NOT NULL DEFAULT 0,
    edge_count INTEGER NOT NULL DEFAULT 0,
    db_path TEXT,
    PRIMARY KEY (project_id)
);
