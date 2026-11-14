import os

import pytest

# Existing tests exercise legacy tools; keep enabled during tests
os.environ.setdefault("LEARNLOOP_LEGACY_TOOLS", "1")

from learnloop.config import Settings
from learnloop.persistence.db import connect


@pytest.fixture
def settings(tmp_path):
    return Settings(db_path=tmp_path / "test.db")


@pytest.fixture
def conn(settings):
    c = connect(settings.db_path)
    yield c
    c.close()


@pytest.fixture(autouse=True)
def _isolate_learnloop_data(tmp_path_factory, monkeypatch):
    if "LEARNLOOP_DATA_DIR" not in os.environ:
        d = tmp_path_factory.mktemp("ll_data")
        monkeypatch.setenv("LEARNLOOP_DATA_DIR", str(d))

