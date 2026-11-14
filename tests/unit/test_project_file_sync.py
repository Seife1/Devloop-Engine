"""Unit tests for automatic project file indexing and auto-healing knowledge registration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from learnloop.config import Settings
from learnloop.domain.errors import ValidationError
from learnloop.persistence.db import connect
from learnloop.server import build_server
from learnloop.services import capture_service, knowledge_service, tour_service


async def call(server, name, args):
    result = await server.call_tool(name, args)
    if isinstance(result, tuple) and len(result) > 1 and isinstance(result[1], dict):
        return result[1]
    content = result[0] if isinstance(result, tuple) else result
    return json.loads(content[0].text)


@pytest.fixture
def test_repo(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "main.py").write_text("print('hello')\n")
    (repo / "app.py").write_text("def app(): pass\n")
    (repo / "pyproject.toml").write_text("[project]\nname = 'test'\n")
    (repo / "src").mkdir()
    (repo / "src" / "service.py").write_text("class Service: pass\n")
    return repo


def test_sync_project_files_populates_baseline_snapshot(tmp_path: Path, test_repo: Path):
    """sync_project_files indexes repository files into commits table as origin='backfill'."""
    db_path = tmp_path / "test.db"
    conn = connect(db_path)

    proj = capture_service.start_project(conn, "test_proj", str(test_repo.resolve()))
    pid = proj["id"]

    # Explicitly check commits table has baseline
    rows = conn.execute("SELECT * FROM commits WHERE project_id=?", (pid,)).fetchall()
    assert len(rows) >= 1
    baseline = rows[0]
    assert baseline["origin"] == "backfill"

    files = json.loads(baseline["files"])
    assert "main.py" in files
    assert "app.py" in files
    assert "pyproject.toml" in files
    assert "src/service.py" in files


def test_tour_automatically_discovers_uncommitted_repo_files(tmp_path: Path, test_repo: Path):
    """get_project_tour discovers real files even when no git commit was ever recorded."""
    db_path = tmp_path / "test.db"
    conn = connect(db_path)

    conn.execute(
        "INSERT INTO projects (id, name, repo_path, created_at) VALUES ('p_tour', 'TourProj', ?, '2026-01-01T00:00:00Z')",
        (str(test_repo.resolve()),),
    )
    conn.commit()

    # Note: commits table has 0 rows before this call
    assert conn.execute("SELECT COUNT(*) FROM commits WHERE project_id='p_tour'").fetchone()[0] == 0

    # Tour must auto-sync and find all files
    bundle = tour_service.get_project_tour(conn, "p_tour")
    assert "main.py" in bundle["entry_point_candidates"] or "app.py" in bundle["entry_point_candidates"]
    assert "pyproject.toml" in bundle["manifest_files"]
    assert bundle["uncovered_total"] >= 4


def test_register_knowledge_item_auto_heals_when_files_exist_on_disk(tmp_path: Path, test_repo: Path):
    """register_knowledge_item succeeds for files that exist on disk even if not in hook commits."""
    db_path = tmp_path / "test.db"
    conn = connect(db_path)

    conn.execute(
        "INSERT INTO projects (id, name, repo_path, created_at) VALUES ('p_reg', 'RegProj', ?, '2026-01-01T00:00:00Z')",
        (str(test_repo.resolve()),),
    )
    conn.commit()

    # Registering a real file on disk succeeds without error
    item = knowledge_service.register_knowledge_item(
        conn=conn,
        project_id="p_reg",
        key="core_service",
        title="Core Service",
        kind="component",
        band="basic",
        files=["src/service.py"],
        summary="Service component handling logic",
    )
    assert item["key"] == "core_service"

    # Truly nonexistent files are still rejected
    with pytest.raises(ValidationError) as exc:
        knowledge_service.register_knowledge_item(
            conn=conn,
            project_id="p_reg",
            key="fake_item",
            title="Fake",
            kind="component",
            band="basic",
            files=["src/nonexistent_hallucinated.py"],
            summary="Fake component",
        )
    assert "nonexistent_hallucinated.py" in str(exc.value)


@pytest.mark.asyncio
async def test_explore_project_sync_and_tour_via_mcp(tmp_path: Path, test_repo: Path):
    """explore_project(action='sync') and action='tour' work end-to-end via FastMCP server."""
    db_path = tmp_path / "test.db"
    settings = Settings(db_path=db_path)
    server = build_server(settings)

    await call(
        server,
        "track_intent",
        {"action": "init_project", "name": "e2e_proj", "repo_path": str(test_repo.resolve())},
    )

    # Call explore_project action=sync
    res_sync = await call(server, "explore_project", {"action": "sync"})
    assert res_sync["status"] == "synchronized"
    assert res_sync["indexed_files_count"] >= 4

    # Call explore_project action=tour
    res_tour = await call(server, "explore_project", {"action": "tour"})
    assert res_tour["uncovered_total"] >= 4
    assert len(res_tour["manifest_files"]) >= 1

