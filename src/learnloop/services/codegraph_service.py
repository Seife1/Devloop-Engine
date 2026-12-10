"""CodeGraph adapter: read-only bridge to the local .codegraph/codegraph.db AST index.

Provides symbol lookup, blast-radius computation, call-trace extraction,
and topological cognitive-band classification. All queries are read-only.
Gracefully returns None/empty when CodeGraph is not indexed for this repo.
"""

from __future__ import annotations

import logging
import sqlite3
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator, Optional

log = logging.getLogger(__name__)

# CodeGraph's real index schema: `nodes(id, kind, name, file_path, start_line, end_line,
# signature, ...)` and `edges(source, target, kind, ...)`. Columns are aliased below so the
# dicts returned by this service keep the stable keys: type, file, line, end_line, signature.
_NODE_COLS = (
    "n.id AS id, n.name AS name, n.kind AS type, n.file_path AS file, "
    "n.start_line AS line, n.end_line AS end_line, n.signature AS signature"
)
# Structural rows that are not meaningful "symbols" for learning or impact analysis.
_NON_SYMBOL_KINDS = "('file', 'import', 'export', 'parameter')"
_SYMBOL_FILTER = f"n.kind NOT IN {_NON_SYMBOL_KINDS}"
_IMPACT_EDGES = "('calls', 'references', 'imports')"
_CENTRALITY_EDGES = "('calls', 'references')"


class CodeGraphService:
    """Read-only adapter for querying a local CodeGraph Tree-sitter index."""

    def __init__(self, repo_path: Path):
        self.repo_path = repo_path.resolve()
        self.db_path = self.repo_path / ".codegraph" / "codegraph.db"

    # ── Availability ──────────────────────────────────────────────

    @property
    def is_available(self) -> bool:
        """True when the CodeGraph DB exists and has the nodes and edges tables."""
        if not self.db_path.exists():
            return False
        try:
            with self._connect() as conn:
                conn.execute("SELECT 1 FROM nodes LIMIT 1")
                conn.execute("SELECT 1 FROM edges LIMIT 1")
            return True
        except (sqlite3.Error, OSError):
            return False

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        """Open a read-only connection to the CodeGraph SQLite database, closing it on exit."""
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            try:
                conn.close()
            except Exception:
                pass

    # ── Symbol Lookup ─────────────────────────────────────────────

    def search_symbols(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Search symbols by name substring. Returns list of symbol metadata dicts."""
        if not self.is_available:
            return []
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    f"SELECT {_NODE_COLS} FROM nodes n WHERE n.name LIKE ? AND {_SYMBOL_FILTER} LIMIT ?",
                    (f"%{query}%", limit),
                ).fetchall()
                return [dict(r) for r in rows]
        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph search_symbols failed: %s", exc)
            return []

    def get_symbol(self, name: str, file_path: str | None = None) -> Optional[dict[str, Any]]:
        """Retrieve exact symbol metadata by name, optionally scoped to a file."""
        if not self.is_available:
            return None
        try:
            with self._connect() as conn:
                if file_path:
                    row = conn.execute(
                        f"SELECT {_NODE_COLS} FROM nodes n WHERE n.name = ? AND n.file_path = ? AND {_SYMBOL_FILTER} LIMIT 1",
                        (name, file_path),
                    ).fetchone()
                else:
                    row = conn.execute(
                        f"SELECT {_NODE_COLS} FROM nodes n WHERE n.name = ? AND {_SYMBOL_FILTER} LIMIT 1", (name,)
                    ).fetchone()
                return dict(row) if row else None
        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph get_symbol failed: %s", exc)
            return None

    def get_symbols_in_file(self, file_path: str) -> list[dict[str, Any]]:
        """List all symbols defined in a specific file."""
        if not self.is_available:
            return []
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    f"SELECT {_NODE_COLS} FROM nodes n WHERE n.file_path = ? AND {_SYMBOL_FILTER} ORDER BY n.start_line ASC", (file_path,)
                ).fetchall()
                return [dict(r) for r in rows]
        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph get_symbols_in_file failed: %s", exc)
            return []

    # ── Call Graph Queries ────────────────────────────────────────

    def get_callers(self, symbol_name: str) -> list[dict[str, Any]]:
        """Find all symbols that call the given symbol (incoming edges)."""
        if not self.is_available:
            return []
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    f"SELECT DISTINCT {_NODE_COLS} FROM edges e JOIN nodes n ON e.source = n.id "
                    f"WHERE e.target IN (SELECT id FROM nodes WHERE name = ?) "
                    f"AND e.kind IN {_IMPACT_EDGES} AND {_SYMBOL_FILTER}",
                    (symbol_name,),
                ).fetchall()
                return [dict(r) for r in rows]
        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph get_callers failed: %s", exc)
            return []

    def get_callees(self, symbol_name: str) -> list[dict[str, Any]]:
        """Find all symbols called by the given symbol (outgoing edges)."""
        if not self.is_available:
            return []
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    f"SELECT DISTINCT {_NODE_COLS} FROM edges e JOIN nodes n ON e.target = n.id "
                    f"WHERE e.source IN (SELECT id FROM nodes WHERE name = ?) "
                    f"AND e.kind IN {_IMPACT_EDGES} AND {_SYMBOL_FILTER}",
                    (symbol_name,),
                ).fetchall()
                return [dict(r) for r in rows]
        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph get_callees failed: %s", exc)
            return []

    # ── Blast Radius (Transitive Impact) ──────────────────────────

    def get_blast_radius(
        self, modified_symbols: list[str], max_depth: int = 5
    ) -> set[str]:
        """Compute transitive set of symbols affected if modified_symbols change.

        Uses BFS over incoming call edges (reverse call graph) up to max_depth.
        Returns a set of impacted symbol names (excluding the seeds themselves).
        """
        if not self.is_available or not modified_symbols:
            return set()
        try:
            with self._connect() as conn:
                # Resolve seed symbol IDs
                placeholders = ",".join("?" for _ in modified_symbols)
                seed_rows = conn.execute(
                    f"SELECT n.id, n.name FROM nodes n WHERE n.name IN ({placeholders}) AND {_SYMBOL_FILTER}",
                    modified_symbols,
                ).fetchall()
                seed_ids = {r["id"] for r in seed_rows}
                seed_names = {r["name"] for r in seed_rows}

                if not seed_ids:
                    return set()

                visited: set[str] = set(seed_ids)
                impacted_names: set[str] = set()
                frontier = deque(seed_ids)
                depth = 0

                while frontier and depth < max_depth:
                    next_frontier: list[str] = []
                    batch_ids = list(frontier)
                    ph = ",".join("?" for _ in batch_ids)
                    rows = conn.execute(
                        f"SELECT e.source, n.name FROM edges e "
                        f"JOIN nodes n ON e.source = n.id "
                        f"WHERE e.target IN ({ph}) "
                        f"AND e.kind IN {_IMPACT_EDGES} AND {_SYMBOL_FILTER}",
                        batch_ids,
                    ).fetchall()
                    for r in rows:
                        if r["source"] not in visited:
                            visited.add(r["source"])
                            impacted_names.add(r["name"])
                            next_frontier.append(r["source"])
                    frontier = deque(next_frontier)
                    depth += 1

                return impacted_names - seed_names
        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph get_blast_radius failed: %s", exc)
            return set()

    # ── Call Trace (Shortest Path) ────────────────────────────────

    def get_call_trace(
        self, from_symbol: str, to_symbol: str, max_depth: int = 10
    ) -> list[str]:
        """Find shortest call path from `from_symbol` to `to_symbol`.

        Returns ordered list of symbol names forming the path, or empty if none found.
        """
        if not self.is_available:
            return []
        try:
            with self._connect() as conn:
                src = conn.execute(
                    f"SELECT n.id FROM nodes n WHERE n.name = ? AND {_SYMBOL_FILTER} LIMIT 1", (from_symbol,)
                ).fetchone()
                dst = conn.execute(
                    f"SELECT n.id FROM nodes n WHERE n.name = ? AND {_SYMBOL_FILTER} LIMIT 1", (to_symbol,)
                ).fetchone()
                if not src or not dst:
                    return []

                src_id, dst_id = src["id"], dst["id"]
                if src_id == dst_id:
                    return [from_symbol]

                # BFS from source following outgoing call edges
                visited: dict[str, str | None] = {src_id: None}
                frontier = deque([src_id])
                found = False
                depth = 0

                while frontier and depth < max_depth:
                    next_frontier: list[str] = []
                    batch_ids = list(frontier)
                    ph = ",".join("?" for _ in batch_ids)
                    rows = conn.execute(
                        f"SELECT e.source, e.target FROM edges e "
                        f"WHERE e.source IN ({ph}) "
                        f"AND e.kind IN {_IMPACT_EDGES}",
                        batch_ids,
                    ).fetchall()
                    for r in rows:
                        if r["target"] not in visited:
                            visited[r["target"]] = r["source"]
                            next_frontier.append(r["target"])
                            if r["target"] == dst_id:
                                found = True
                                break
                    if found:
                        break
                    frontier = deque(next_frontier)
                    depth += 1

                if not found:
                    return []

                # Reconstruct path
                path_ids: list[str] = []
                current: str | None = dst_id
                while current is not None:
                    path_ids.append(current)
                    current = visited.get(current)
                path_ids.reverse()

                # Resolve IDs to names
                ph = ",".join("?" for _ in path_ids)
                name_rows = conn.execute(
                    f"SELECT id, name FROM nodes WHERE id IN ({ph})", path_ids
                ).fetchall()
                id_to_name = {r["id"]: r["name"] for r in name_rows}
                return [id_to_name.get(pid, pid) for pid in path_ids]

        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph get_call_trace failed: %s", exc)
            return []

    # ── Cognitive Band Classification ─────────────────────────────

    def get_cognitive_bands(self) -> dict[str, list[dict[str, Any]]]:
        """Classify all symbols into 3 cognitive bands based on in-degree centrality.

        Band 1 (basic):        In-degree 0 — entry points, CLI handlers, routes
        Band 2 (intermediate): In-degree 1-5 — orchestrators, managers
        Band 3 (advanced):     In-degree > 5 — core utilities, low-level engines
        """
        if not self.is_available:
            return {"basic": [], "intermediate": [], "advanced": []}
        try:
            with self._connect() as conn:
                # Count incoming edges per symbol
                rows = conn.execute(
                    f"SELECT {_NODE_COLS}, COALESCE(ic.in_count, 0) AS in_degree "
                    f"FROM nodes n "
                    f"LEFT JOIN ("
                    f"  SELECT target, COUNT(*) AS in_count "
                    f"  FROM edges WHERE kind IN {_CENTRALITY_EDGES} "
                    f"  GROUP BY target"
                    f") ic ON n.id = ic.target "
                    f"WHERE {_SYMBOL_FILTER} "
                    f"ORDER BY in_degree ASC"
                ).fetchall()

                bands: dict[str, list[dict[str, Any]]] = {
                    "basic": [],
                    "intermediate": [],
                    "advanced": [],
                }
                for r in rows:
                    entry = dict(r)
                    deg = entry.get("in_degree", 0)
                    if deg == 0:
                        bands["basic"].append(entry)
                    elif deg <= 5:
                        bands["intermediate"].append(entry)
                    else:
                        bands["advanced"].append(entry)
                return bands
        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph get_cognitive_bands failed: %s", exc)
            return {"basic": [], "intermediate": [], "advanced": []}

    # ── File-Level Helpers ────────────────────────────────────────

    def get_modified_symbols_in_files(self, file_paths: list[str]) -> list[str]:
        """Return all symbol names defined in the given files (for commit analysis)."""
        if not self.is_available or not file_paths:
            return []
        try:
            with self._connect() as conn:
                ph = ",".join("?" for _ in file_paths)
                rows = conn.execute(
                    f"SELECT DISTINCT n.name FROM nodes n WHERE n.file_path IN ({ph}) AND {_SYMBOL_FILTER}",
                    file_paths,
                ).fetchall()
                return [r["name"] for r in rows]
        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph get_modified_symbols_in_files failed: %s", exc)
            return []

    def get_stats(self) -> dict[str, Any]:
        """Return index statistics (symbol count, edge count, file count)."""
        if not self.is_available:
            return {"available": False}
        try:
            with self._connect() as conn:
                sym_count = conn.execute(f"SELECT COUNT(*) FROM nodes n WHERE {_SYMBOL_FILTER}").fetchone()[0]
                edge_count = conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
                file_count = conn.execute(
                    f"SELECT COUNT(DISTINCT n.file_path) FROM nodes n WHERE {_SYMBOL_FILTER}"
                ).fetchone()[0]
                return {
                    "available": True,
                    "symbol_count": sym_count,
                    "edge_count": edge_count,
                    "file_count": file_count,
                    "db_path": str(self.db_path),
                }
        except (sqlite3.Error, OSError) as exc:
            log.debug("CodeGraph get_stats failed: %s", exc)
            return {"available": False, "error": str(exc)}


def get_codegraph_status(repo_path: Path) -> dict[str, Any]:
    """Describe where a repo stands with CodeGraph, and the single next step for the user.

    state is one of:
      - "indexed":            index present and readable (token savings are active)
      - "not_indexed":        CodeGraph is installed but this repo has no index yet
      - "unrecognized_index": a .codegraph/codegraph.db exists but does not match the expected schema
      - "not_installed":      no CodeGraph binary found (CodeGraph is optional)
    """
    from learnloop.integrator import LearnLoopIntegrator

    cg = CodeGraphService(repo_path)
    resolved = LearnLoopIntegrator._resolve_codegraph_command()
    binary = resolved[0] if resolved else None

    if cg.db_path.exists():
        if cg.is_available:
            stats = cg.get_stats()
            return {
                "state": "indexed",
                "binary": binary,
                "symbol_count": stats.get("symbol_count", 0),
                "message": f"indexed ({stats.get('symbol_count', 0)} symbols)",
                "next_step": None if binary else "Install CodeGraph (npm i -g @colbymchenry/codegraph) and re-run `learnloop init` so your AI can query it.",
            }
        return {
            "state": "unrecognized_index",
            "binary": binary,
            "message": "an index exists but its schema is not recognized",
            "next_step": "Run `codegraph init` again to rebuild it, or update CodeGraph.",
        }
    if binary:
        return {
            "state": "not_indexed",
            "binary": binary,
            "message": "installed, but this repo is not indexed",
            "next_step": "Run `codegraph init` in this repo so your AI can look up code without grepping or reading whole files.",
        }
    return {
        "state": "not_installed",
        "binary": None,
        "message": "not installed (optional)",
        "next_step": "Optional, saves AI tokens: `npm i -g @colbymchenry/codegraph`, then `codegraph init` in this repo.",
    }
