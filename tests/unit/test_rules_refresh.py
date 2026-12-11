"""Existing installs must pick up new rules (e.g. the CodeGraph line) without --force,
and the CodeGraph rule must degrade to the pre-CodeGraph workflow when the tool is absent."""
from pathlib import Path
from unittest.mock import patch

import pytest

from learnloop.integrator import LearnLoopIntegrator as L

NEW = L.CANONICAL_RULES
OLD = "\n".join(line for line in NEW.split("\n") if not line.startswith("9.")).strip() + "\n"


def test_refresh_replaces_only_our_block():
    cur = "# Mine\n\nkeep\n\n" + OLD + "\ntrailing user text\n"
    out = L.refresh_rules_text(cur, NEW)
    assert "codegraph_explore" in out
    assert out.startswith("# Mine\n\nkeep\n\n")
    assert out.endswith("\ntrailing user text\n")
    assert L.refresh_rules_text(out, NEW) == out  # idempotent


def test_refresh_ignores_files_without_our_block():
    assert L.refresh_rules_text("LearnLoop is mentioned but no block", NEW) is None


def test_refresh_preserves_crlf():
    cur = OLD.replace("\n", "\r\n")
    out = L.refresh_rules_text(cur, NEW)
    assert "\r\n" in out and "\n" not in out.replace("\r\n", "")


@pytest.fixture
def integ(tmp_path):
    with patch("pathlib.Path.home", return_value=tmp_path / "home"):
        yield L(project_root=tmp_path / "p", in_repo=True)


def test_write_rule_file_updates_outdated_block_without_force(integ, tmp_path):
    integ.quiet = True
    f = tmp_path / "CLAUDE.md"
    f.write_text("my own notes\n\n" + OLD, encoding="utf-8")
    assert integ._write_rule_file(f, NEW.strip(), force=False)
    text = f.read_text(encoding="utf-8")
    assert "codegraph_explore" in text and text.startswith("my own notes")
    assert any("Updated LearnLoop agent rules" in n for n in integ.notices)


def test_write_rule_file_leaves_current_file_untouched(integ, tmp_path):
    integ.quiet = True
    f = tmp_path / "CLAUDE.md"
    f.write_text("x\n\n" + NEW.strip() + "\n", encoding="utf-8")
    before = f.read_text(encoding="utf-8")
    integ._write_rule_file(f, NEW.strip(), force=False)
    assert f.read_text(encoding="utf-8") == before
    assert integ.notices == []


def test_rules_status(integ, tmp_path):
    f = tmp_path / "CLAUDE.md"
    with patch.object(L, "rules_locations", return_value=[f]):
        assert integ.rules_status("claude") == "missing"
        f.write_text(OLD, encoding="utf-8")
        assert integ.rules_status("claude") == "outdated"
        f.write_text(NEW, encoding="utf-8")
        assert integ.rules_status("claude") == "current"


def test_codegraph_rule_is_conditional_with_legacy_fallback():
    rule = next(l for l in NEW.splitlines() if l.startswith("9."))
    assert "if a `codegraph_explore` tool is available" in rule
    assert "fall back to normal tools" in rule
    assert "learnloop://instructions/current" in NEW  # LearnLoop's own tools never depend on CodeGraph
