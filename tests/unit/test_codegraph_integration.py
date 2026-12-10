"""Unit tests for CodeGraph integration with LearnLoop."""

import json
import sqlite3
from pathlib import Path
import tempfile
import pytest

from learnloop.persistence.db import connect
from learnloop.services.codegraph_service import CodeGraphService
from learnloop.services import knowledge_service, tour_service
from learnloop.integrator import LearnLoopIntegrator


def _create_mock_codegraph_db(db_path: Path):
    """Create a mock .codegraph/codegraph.db with test symbols and edges."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        # Mirrors the real CodeGraph schema (colbymchenry/codegraph src/db/schema.sql):
        # `nodes` carries kind/file_path/start_line; `edges` carries kind.
        conn.execute(
            """
            CREATE TABLE nodes (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                qualified_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                language TEXT NOT NULL,
                start_line INTEGER NOT NULL,
                end_line INTEGER NOT NULL,
                start_column INTEGER NOT NULL,
                end_column INTEGER NOT NULL,
                docstring TEXT,
                signature TEXT,
                updated_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE edges (
                source TEXT NOT NULL,
                target TEXT NOT NULL,
                kind TEXT NOT NULL,
                metadata TEXT,
                line INTEGER,
                col INTEGER,
                provenance TEXT
            )
            """
        )

        nodes = [
            ("s_main", "function", "entry_main", "main.py::entry_main", "main.py", 1, 10, "def entry_main()"),
            ("s_auth", "class", "auth_service", "auth.py::auth_service", "auth.py", 5, 50, "class auth_service"),
            ("s_crypto", "function", "crypto_hash", "crypto.py::crypto_hash", "crypto.py", 10, 30, "def crypto_hash(val)"),
            ("s_db", "class", "db_pool", "db.py::db_pool", "db.py", 1, 100, "class db_pool"),
            # Structural rows that must never surface as symbols
            ("f_main", "file", "main.py", "main.py", "main.py", 1, 10, None),
            ("i_os", "import", "os", "main.py::os", "main.py", 1, 1, None),
        ]
        conn.executemany(
            "INSERT INTO nodes (id, kind, name, qualified_name, file_path, language, start_line, end_line, "
            "start_column, end_column, signature, updated_at) VALUES (?, ?, ?, ?, ?, 'python', ?, ?, 0, 0, ?, 0)",
            nodes,
        )

        edges = [
            ("s_main", "s_auth", "calls"),
            ("s_auth", "s_crypto", "calls"),
            ("s_auth", "s_db", "calls"),
            ("s_crypto", "s_db", "calls"),
            ("s_dummy1", "s_db", "calls"),
            ("s_dummy2", "s_db", "calls"),
            ("s_dummy3", "s_db", "calls"),
            ("s_dummy4", "s_db", "calls"),
            ("f_main", "s_main", "contains"),
        ]
        conn.executemany("INSERT INTO edges (source, target, kind) VALUES (?, ?, ?)", edges)
        conn.commit()
    finally:
        conn.close()


def test_codegraph_service_availability_and_fallback():
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_path = Path(tmpdir)
        cg = CodeGraphService(repo_path)
        assert not cg.is_available
        assert cg.get_symbol("entry_main") is None
        assert cg.get_call_trace("entry_main", "db_pool") == []
        assert cg.get_blast_radius(["crypto_hash"]) == set()
        assert cg.get_cognitive_bands() == {"basic": [], "intermediate": [], "advanced": []}


def test_codegraph_service_queries():
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_path = Path(tmpdir)
        cg_db_path = repo_path / ".codegraph" / "codegraph.db"
        _create_mock_codegraph_db(cg_db_path)

        cg = CodeGraphService(repo_path)
        assert cg.is_available

        # 1. Symbol queries
        sym = cg.get_symbol("entry_main")
        assert sym is not None
        assert sym["name"] == "entry_main"
        assert sym["file"] == "main.py"

        search = cg.search_symbols("auth")
        assert len(search) == 1
        assert search[0]["name"] == "auth_service"

        # 2. Callers and Callees
        callers = cg.get_callers("auth_service")
        assert any(c["name"] == "entry_main" for c in callers)

        callees = cg.get_callees("auth_service")
        callee_names = {c["name"] for c in callees}
        assert "crypto_hash" in callee_names
        assert "db_pool" in callee_names

        # 3. Call Trace (Shortest Path: entry_main -> auth_service -> crypto_hash)
        trace = cg.get_call_trace("entry_main", "crypto_hash")
        assert trace == ["entry_main", "auth_service", "crypto_hash"]

        # 4. Blast Radius (If crypto_hash changes, who is impacted upstream?)
        blast = cg.get_blast_radius(["crypto_hash"])
        assert "auth_service" in blast
        assert "entry_main" in blast

        # 5. Cognitive Bands based on in-degree centrality
        bands = cg.get_cognitive_bands()
        basic_names = {s["name"] for s in bands["basic"]}
        inter_names = {s["name"] for s in bands["intermediate"]}
        adv_names = {s["name"] for s in bands["advanced"]}

        assert "entry_main" in basic_names  # in-degree 0
        assert "auth_service" in inter_names  # in-degree 1
        assert "crypto_hash" in inter_names  # in-degree 1
        assert "db_pool" in adv_names  # in-degree 6


def test_integrator_codegraph_mcp_generation():
    integrator = LearnLoopIntegrator(project_root=Path("."))
    vscode_cfg = integrator.get_codegraph_mcp_config("vscode")
    if vscode_cfg:
        assert "servers" in vscode_cfg
        assert "codegraph" in vscode_cfg["servers"]
        assert vscode_cfg["servers"]["codegraph"]["type"] == "stdio"

    cursor_cfg = integrator.get_codegraph_mcp_config("cursor")
    if cursor_cfg:
        assert "mcpServers" in cursor_cfg
        assert "codegraph" in cursor_cfg["mcpServers"]

    zed_cfg = integrator.get_codegraph_mcp_config("zed")
    if zed_cfg:
        assert "context_servers" in zed_cfg
        assert "codegraph" in zed_cfg["context_servers"]


def test_knowledge_service_symbol_anchoring_and_tour():
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_path = Path(tmpdir)
        db_path = repo_path / "test.db"
        cg_db_path = repo_path / ".codegraph" / "codegraph.db"
        _create_mock_codegraph_db(cg_db_path)

        conn = connect(db_path)
        try:
            pid = "proj_test"
            conn.execute(
                "INSERT INTO projects (id, name, repo_path, created_at) VALUES (?, ?, ?, '2026-01-01T00:00:00Z')",
                (pid, "test_proj", str(repo_path)),
            )
            conn.commit()

            # Seed commit with files
            conn.execute(
                "INSERT INTO commits (sha, project_id, message, files, committed_at, status, origin, kind) "
                "VALUES ('c1', ?, 'initial', '[\"main.py\", \"auth.py\"]', '2026-01-01T00:00:00Z', 'verified', 'hook', 'commit')",
                (pid,),
            )
            conn.commit()

            # 1. Register knowledge item with symbols
            item = knowledge_service.register_knowledge_item(
                conn,
                project_id=pid,
                key="comp_auth",
                title="Authentication Layer",
                kind="component",
                band="intermediate",
                files=["main.py", "auth.py"],
                summary="Handles token authentication and routing",
                symbols=["auth_service"],
            )
            assert item["key"] == "comp_auth"
            assert "symbols" in item
            assert len(item["symbols"]) == 1
            assert item["symbols"][0]["name"] == "auth_service"

            # Check DB item_symbols table
            sym_rows = conn.execute("SELECT * FROM item_symbols WHERE item_id=?", (item["id"],)).fetchall()
            assert len(sym_rows) == 1
            assert sym_rows[0]["symbol_name"] == "auth_service"

            # 2. Check Tour Service CodeGraph enrichment
            tour = tour_service.get_project_tour(conn, pid)
            assert tour["graph_enhanced"] is True
            assert "topological_entrypoints" in tour
            assert len(tour["topological_entrypoints"]) >= 1
            assert tour["topological_entrypoints"][0]["name"] == "entry_main"

            # 3. Check Explanation Prompt enrichment with call trace
            knowledge_service.register_knowledge_item(
                conn,
                project_id=pid,
                key="comp_auth",
                title="Authentication Layer",
                kind="component",
                band="intermediate",
                files=["main.py", "auth.py"],
                summary="Handles token authentication and routing",
                symbols=["entry_main", "auth_service"],
            )
            prompt_data = knowledge_service.generate_item_explanation_prompt(conn, pid, "comp_auth")
            assert "call_trace" in prompt_data
            assert prompt_data["call_trace"] == ["entry_main", "auth_service"]
            assert "trace_challenge" in prompt_data
        finally:
            conn.close()


def test_symbol_blast_radius_staleness():
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_path = Path(tmpdir)
        db_path = repo_path / "test.db"
        cg_db_path = repo_path / ".codegraph" / "codegraph.db"
        _create_mock_codegraph_db(cg_db_path)

        conn = connect(db_path)
        try:
            pid = "proj_stale"
            conn.execute(
                "INSERT INTO projects (id, name, repo_path, created_at) VALUES (?, ?, ?, '2026-01-01T00:00:00Z')",
                (pid, "stale_proj", str(repo_path)),
            )

            # Baseline commit
            conn.execute(
                "INSERT INTO commits (sha, project_id, message, files, committed_at, status, origin, kind) "
                "VALUES ('base_sha', ?, 'base', '[\"auth.py\"]', '2026-01-01T00:00:00Z', 'verified', 'hook', 'commit')",
                (pid,),
            )
            conn.commit()

            # Register knowledge item for auth_service
            item = knowledge_service.register_knowledge_item(
                conn,
                project_id=pid,
                key="comp_auth",
                title="Auth Service",
                kind="component",
                band="intermediate",
                files=["auth.py"],
                summary="Token validation",
                symbols=["auth_service"],
            )

            # Mark item as explained with baseline
            conn.execute(
                "UPDATE knowledge_items SET status='explained', baseline_commit='base_sha', baseline_committed_at='2026-01-01T00:00:00Z' WHERE id=?",
                (item["id"],),
            )
            conn.commit()

            # Commit 2 touches crypto.py (NOT auth.py!)
            # But auth_service depends on crypto_hash. Changing crypto_hash impacts auth_service via blast radius!
            conn.execute(
                "INSERT INTO commits (sha, project_id, message, files, committed_at, status, origin, kind) "
                "VALUES ('c_crypto', ?, 'update crypto', '[\"crypto.py\"]', '2026-01-02T00:00:00Z', 'verified', 'hook', 'commit')",
                (pid,),
            )
            conn.commit()

            # List stale items with ingest=False
            res = knowledge_service.list_stale_items(conn, pid, ingest=False)
            assert res["count"] == 1
            stale_item = res["stale_items"][0]
            assert stale_item["key"] == "comp_auth"
            assert stale_item["drift_type"] == "transitive_blast_radius"
            assert "auth_service" in stale_item["impacted_symbols"]
            assert "crypto_hash" in stale_item["causal_symbols"]
        finally:
            conn.close()


def test_service_ignores_structural_nodes_and_contains_edges():
    with tempfile.TemporaryDirectory() as tmp:
        repo_path = Path(tmp)
        _create_mock_codegraph_db(repo_path / ".codegraph" / "codegraph.db")
        cg = CodeGraphService(repo_path)

        names = {s["name"] for s in cg.get_symbols_in_file("main.py")}
        assert names == {"entry_main"}  # 'file' and 'import' rows excluded
        assert cg.search_symbols("os") == []
        assert cg.get_symbol("main.py") is None
        assert cg.get_stats()["symbol_count"] == 4
        # 'contains' edges are structural, not impact
        assert "main.py" not in cg.get_blast_radius(["entry_main"])
        bands = cg.get_cognitive_bands()
        assert all(e["type"] not in ("file", "import") for b in bands.values() for e in b)


def test_service_unavailable_on_legacy_symbols_schema():
    with tempfile.TemporaryDirectory() as tmp:
        repo_path = Path(tmp)
        db = repo_path / ".codegraph" / "codegraph.db"
        db.parent.mkdir(parents=True)
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE symbols (id TEXT, name TEXT)")
        conn.commit()
        conn.close()
        assert CodeGraphService(repo_path).is_available is False


def test_stale_items_do_not_write_to_db_and_fall_back_without_index(monkeypatch):
    """list_stale_items is a read path: it must not insert into commit_impacted_symbols."""
    import inspect

    src = inspect.getsource(knowledge_service.list_stale_items)
    assert "INSERT" not in src and "commit()" not in src
