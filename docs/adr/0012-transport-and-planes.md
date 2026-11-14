# ADR-0012: Transport Architecture and Two-Plane Design

**Status:** Accepted  
**Date:** 2026-11-07  
**Supersedes:** Parts of ADR-0003 (hook writes queue) and ADR-0011 (IDE detection)

---

## Context

A code review identified three structural problems:

1. **Mixed transports**: `get_mcp_config()` was building server objects that combined
   `{"command","args"}` (stdio) with `{"type","url"}` or `{"serverUrl"}` (HTTP) in the
   same object. No MCP client accepts a hybrid object; each client expects exactly one
   transport type.

2. **Fake HTTP MCP**: The `/sse` and `/mcp` routes in `http_server.py` were
   hand-written JSON-RPC handlers — not real Streamable HTTP. They returned wrong
   directions for notifications, lacked `Mcp-Session-Id`, advertised empty prompts and
   resources, and used a random `id` on `GET /mcp`.

3. **Silent-path dependency on agent rules**: The session briefing and reconcile were
   documented as triggered by rules files (`AGENTS.md`). If the agent was lazy or the
   IDE had no instruction file, nothing ran. The capture plane must work without any
   agent involvement.

---

## Decision

### 1. Default Transport: stdio only

`learnloop serve` is the **only** command that `learnloop init` writes for any IDE.
Stdio is reliable, universal, and needs no open port. HTTP MCP is optional.

```
learnloop serve   →  reads stdin / writes stdout (FastMCP stdio transport)
learnloop http    →  starts FastMCP Streamable HTTP on port 8765 (optional)
```

### 2. HTTP MCP must be real Streamable HTTP via FastMCP

When HTTP transport is used, it **must** be the real FastMCP Streamable HTTP ASGI app
mounted at `/mcp`:

```python
# Correct mount — FastMCP 1.x
mcp_asgi = mcp_server.streamable_http_app()
app.mount("/mcp", mcp_asgi)
```

The old hand-written `/sse`, `/mcp/v1/tools`, `/mcp/v1/call` and `GET /mcp` endpoints
are removed. FastAPI keeps the dashboard, `/health`, and `/api/*` REST endpoints.

### 3. One transport per host config — never hybrid

A config written by `init` must contain **either** a `command`/`args` entry (stdio)
**or** a `url`/`serverUrl` entry (HTTP) — never both. The stdio entry is always the
default. An HTTP entry is only written when the user explicitly opts in with
`--transport http`.

**Wrong (hybrid — no client accepts this):**
```json
{ "command": "learnloop", "args": ["serve"], "url": "http://127.0.0.1:8765/mcp" }
```

**Correct (stdio):**
```json
{ "command": "learnloop", "args": ["serve"] }
```

### 4. Ghost-mode rules placement — honest mapping

Rules go only where the detected host actually reads them. If a host has no user-level
instruction file, `init` prints a clear notice and tells the user to use `--in-repo`.
The file `~/.learnloop/rules/AGENTS.md` is **removed** as a ghost target because no
agent reads that path by default.

| Host | User-level rules file | Fallback |
|------|----------------------|----------|
| Cursor | `~/.cursor/rules/learnloop.mdc` (`alwaysApply: true`) | — |
| Claude Code | `~/.claude/CLAUDE.md` | — |
| Windsurf | `~/.codeium/windsurf/memories/global_rules.md` | — |
| VS Code Copilot | *(no reliable user-level file)* | print notice; use `--in-repo` |
| Zed | *(no rules file, only MCP tools)* | — |
| Antigravity | `~/.gemini/antigravity/rules/learnloop.md` | — |

### 5. Docs language: captures are silent; dialogue is opt-in

Documentation must **not** say "tools run silently once init'd". The correct framing:

- **Commits are captured silently**: the git post-commit hook runs regardless of the IDE
  or agent state.
- **The learning dialogue is opt-in**: the agent calls tools only when prompted by the
  user (or by a registered MCP prompt like `/review`).

---

## Two-Plane Architecture

```
┌──────────────────────────────────────────────────────────────┐
│  CAPTURE PLANE  (never needs an LLM)                         │
│  ─────────────────────────────────────────────────────────── │
│  git post-commit hook  →  queue file  →  daemon watcher      │
│  daemon: auto-ingest + reconcile + staleness + BRIEFING.md   │
│  learnloop briefing   →  reads SQLite, prints to terminal    │
│  /api/record-commit   →  HTTP intake (also auto-reconciles)  │
│                                                              │
│  Triggered by: git, CLI, HTTP POST. Never by an agent rule.  │
└──────────────────────────────────────────────────────────────┘
                              │ SQLite (shared)
┌──────────────────────────────────────────────────────────────┐
│  DIALOGUE MCP PLANE  (triggered by user or agent in chat)   │
│  ─────────────────────────────────────────────────────────── │
│  4 clustered tools: track_intent, manage_reviews,            │
│                      manage_knowledge, explore_project        │
│  5 prompts:  tour, catch-up, review, interview, did-you-know │
│  5 resources: briefing, due, knowledge, concepts, queue      │
│                                                              │
│  Transport: stdio (default) or Streamable HTTP (optional)    │
└──────────────────────────────────────────────────────────────┘
```

**Rules files** may only describe in-chat behaviour (which tool to call, when to log a
decision, when to register a concept). They must **never** be the scheduler for
briefing or reconcile. If a behaviour must work when the agent is lazy, it cannot live
in `AGENTS.md`.

### Storage Architecture & Paths

Both planes share local SQLite storage in `~/.learnloop/`:
- Database path: `~/.learnloop/learnloop.db` (or overridden via `LEARNLOOP_DB` / in-repo `.learn/learnloop.db`).
- Ghost workspaces: `~/.learnloop/workspaces/<slug-hash>/` (isolated queues, journals, logs; 0 repo pollution).
- Base directory: `~/.learnloop/` (or overridden via `LEARNLOOP_DATA_DIR`).

---

## Consequences

- **Phase 1**: Rewrite `get_mcp_config` and `_integrate_json_config` so each IDE gets a
  single stdio entry with the correct host-specific schema.
- **Phase 2**: Replace the fake `/sse`+`/mcp` handlers with a real FastMCP
  `streamable_http_app()` mount.
- **Phase 3**: The daemon becomes a proper queue watcher that auto-ingests without agent
  involvement. `track_intent(action="reconcile")` becomes idempotent / a status call.
- **Phase 4**: Prompts and resources registered on stdio (and free from HTTP mount).
- **Phase 5**: Rules shrunk to ~20 lines covering only in-chat behaviour.
- **Phase 6**: `setup.ps1` / `setup.sh` delegated to the same integrator logic as
  `learnloop init`.

---

## Verification Status

| Claim | Verified against |
|-------|-----------------|
| FastMCP `streamable_http_app()` returns a Starlette app | `inspect.signature` on v1.30.0 ✅ |
| Zed uses `context_servers` with nested `command.path` | zed.dev official docs ✅ |
| VS Code Copilot uses `"servers"` key in `mcp.json` | visualstudio.com MCP docs ✅ |
| VS Code user `mcp.json` path: `%APPDATA%\Code\User\mcp.json` | visualstudio.com ✅ |
| Antigravity path: `~/.gemini/config/mcp_config.json` | antigravity.google docs ✅ |
| Antigravity schema: `mcpServers` with stdio `command`/`args` | antigravity.google docs ✅ |

