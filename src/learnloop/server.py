from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from mcp.server.fastmcp import FastMCP

from learnloop.config import Settings
from learnloop.mcp import prompts, resources
from learnloop.mcp.guidance import SERVER_INSTRUCTIONS
from learnloop.mcp.tools import cluster
from learnloop.persistence.db import connect


def build_server(settings: Settings | None = None) -> FastMCP:
    settings = settings or Settings.load()

    @contextmanager
    def db() -> Iterator[sqlite3.Connection]:
        conn = connect(settings.db_path)
        try:
            yield conn
        finally:
            conn.close()

    mcp = FastMCP("learnloop", instructions=SERVER_INSTRUCTIONS)
    cluster.register(mcp, db, settings)
    prompts.register(mcp)
    resources.register(mcp, db, settings)
    return mcp
