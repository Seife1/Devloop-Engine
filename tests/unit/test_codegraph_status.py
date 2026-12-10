"""`learnloop init` / `doctor` must say where the repo stands with CodeGraph and the exact next step."""

import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from learnloop.cli import _write_codegraph_status
from learnloop.integrator import LearnLoopIntegrator
from learnloop.services.codegraph_service import get_codegraph_status

BINARY = ("/fake/codegraph", ["serve", "--mcp"])


def _make_index(repo: Path, real_schema: bool = True) -> None:
    db = repo / ".codegraph" / "codegraph.db"
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    if real_schema:
        conn.execute("CREATE TABLE nodes (id TEXT, kind TEXT, name TEXT, file_path TEXT, start_line INT, end_line INT, signature TEXT)")
        conn.execute("CREATE TABLE edges (source TEXT, target TEXT, kind TEXT)")
        conn.execute("INSERT INTO nodes VALUES ('a','function','f','a.py',1,2,'def f()')")
    else:
        conn.execute("CREATE TABLE symbols (id TEXT)")
    conn.commit()
    conn.close()


def _status(repo: Path, binary):
    with patch.object(LearnLoopIntegrator, "_resolve_codegraph_command", return_value=binary):
        return get_codegraph_status(repo)


def test_not_installed_is_optional_and_gives_install_then_init(tmp_path: Path):
    s = _status(tmp_path, None)
    assert s["state"] == "not_installed"
    assert "npm i -g @colbymchenry/codegraph" in s["next_step"] and "codegraph init" in s["next_step"]


def test_installed_but_not_indexed_says_run_codegraph_init(tmp_path: Path):
    s = _status(tmp_path, BINARY)
    assert s["state"] == "not_indexed"
    assert "`codegraph init`" in s["next_step"]


def test_indexed_reports_symbols_and_needs_no_next_step(tmp_path: Path):
    _make_index(tmp_path)
    s = _status(tmp_path, BINARY)
    assert s["state"] == "indexed" and s["symbol_count"] == 1
    assert s["next_step"] is None


def test_indexed_without_binary_asks_to_install_so_the_ai_can_query_it(tmp_path: Path):
    _make_index(tmp_path)
    s = _status(tmp_path, None)
    assert s["state"] == "indexed" and "re-run `learnloop init`" in s["next_step"]


def test_unrecognized_schema_is_reported_not_silently_ignored(tmp_path: Path):
    _make_index(tmp_path, real_schema=False)
    s = _status(tmp_path, BINARY)
    assert s["state"] == "unrecognized_index"
    assert "codegraph init" in s["next_step"]


def test_printed_output_flags_only_actionable_states(tmp_path: Path, capsys):
    with patch.object(LearnLoopIntegrator, "_resolve_codegraph_command", return_value=BINARY):
        _write_codegraph_status(tmp_path)
    out = capsys.readouterr().out
    assert "[!] CodeGraph:" in out and "codegraph init" in out

    with patch.object(LearnLoopIntegrator, "_resolve_codegraph_command", return_value=None):
        _write_codegraph_status(tmp_path)
    out = capsys.readouterr().out
    assert "[!]" not in out  # optional feature: informational, not a warning

    _make_index(tmp_path)
    with patch.object(LearnLoopIntegrator, "_resolve_codegraph_command", return_value=BINARY):
        _write_codegraph_status(tmp_path)
    assert "[OK] CodeGraph: indexed (1 symbols)" in capsys.readouterr().out


def test_status_printer_never_raises(tmp_path: Path):
    with patch("learnloop.services.codegraph_service.get_codegraph_status", side_effect=RuntimeError("boom")):
        assert _write_codegraph_status(tmp_path) is None
