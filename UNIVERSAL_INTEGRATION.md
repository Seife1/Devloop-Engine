# 🚀 LearnLoop Universal Integration

**Zero repo pollution. Zero configuration.** LearnLoop automatically detects your active IDE
session and configures the right tools for your editor.

> [!IMPORTANT]
> **Commits are captured silently** — the git post-commit hook runs regardless of your IDE or
> agent state. **The learning dialogue is opt-in** — the agent calls tools only when you ask
> (e.g., `/review`) or when a MCP prompt is triggered. Tools do NOT "run silently once init'd".

---

## 🔧 One-Command Setup

```bash
# In your project directory
learnloop init
```

This automatically:
1. 🎯 **Detects your active IDE** via environment signals (`CURSOR_TRACE_ID`, `VSCODE_PID`, etc.)
2. 🔒 **Configures ONLY that IDE**: Creates a stdio MCP server entry in the correct host file
3. 🛡️ **Installs git hook**: Non-blocking post-commit tracking in `.learn/`

---

## 🎯 Host Coverage & Integration Matrix

This matrix documents all 8 supported AI coding hosts, their native MCP paths and schemas, rules mechanisms, session-hook capabilities with quoted documentation sources, and verification support levels per capability.

Support levels follow strict honesty rules:
- **verified on a real machine**: Hand-verified and running on an active machine (only Cursor MCP has been executed by a human user on this host).
- **schema-verified only**: Built and validated strictly against verified official documentation schemas.
- **schema-unverified**: Lacks published public documentation schemas or static docs; inferred from ecosystem tooling.
- **unsupported**: The host lacks this mechanism natively or cannot be reached in Ghost Mode without in-repo files.

| Host | MCP Config Path & Schema | MCP Support | Rules Mechanism (In-Repo vs. Ghost) | Rules Support | Session Hook Support & Schema | Hook Support |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Cursor** | Ghost: `~/.cursor/mcp.json`<br>In-Repo: `.cursor/mcp.json`<br>Key: `mcpServers` | **verified on a real machine** | In-Repo: `.cursorrules`<br>Ghost: `~/.cursor/rules/learnloop.mdc` (`alwaysApply: true`) | **schema-verified only** | `~/.cursor/hooks.json` / `.cursor/hooks.json`<br>Event: `sessionStart`<br>Command: `learnloop briefing --brief --json`<br>Stdout: Expects JSON `{"additional_context": "..."}` | **schema-unverified** |
| **VS Code Copilot** | Ghost: `%APPDATA%\Code\User\mcp.json`<br>In-Repo: `.vscode/mcp.json`<br>Key: `servers` (`type: "stdio"`) | **schema-verified only** | In-Repo: `.github/copilot-instructions.md`<br>Ghost: *None* (no user-level file) | **unsupported** (requires `--in-repo`) | None (VS Code Copilot lacks a lifecycle session-start hook engine).<br>*Source:* [VS Code Copilot Docs](https://code.visualstudio.com/docs/copilot/overview) | **unsupported** |
| **Claude Code** | Global CLI config via `claude mcp add learnloop -- learnloop serve` (manual CLI command) | **schema-verified only** | In-Repo: `CLAUDE.md`<br>Ghost: `~/.claude/CLAUDE.md` | **schema-verified only** | `~/.claude/settings.json` / `.claude/settings.json`<br>Event: `SessionStart`<br>Matcher: `startup\|resume`<br>Command: `learnloop briefing --brief`<br>Stdout: Injects plain text into Claude's context window.<br>*Source:* [Claude Code Hooks Docs](https://docs.anthropic.com/en/docs/claude-code/hooks) | **schema-verified only** |
| **Claude Desktop** | `%APPDATA%\Claude\claude_desktop_config.json`<br>Key: `mcpServers` | **schema-verified only** | *None* (Claude Desktop has no disk-based prompt rules) | **unsupported** | None (Claude Desktop provides no local lifecycle hook engine). | **unsupported** |
| **Windsurf** | Ghost: `~/.codeium/windsurf/mcp_config.json`<br>In-Repo: `.windsurf/mcp_config.json`<br>Key: `mcpServers` | **schema-verified only** | In-Repo: `.windsurfrules` or `.windsurf/rules/*.md`<br>Ghost: `~/.codeium/windsurf/memories/global_rules.md` | **schema-verified only** | None (Windsurf Cascade reads memory rules but provides no automated session-start hook executable).<br>*Source:* [Windsurf Cascade Docs](https://docs.codeium.com/windsurf) | **unsupported** |
| **Zed** | Ghost: `%APPDATA%\Zed\settings.json`<br>In-Repo: `.zed/settings.json`<br>Key: `context_servers` (nested `command: {path, args}`) | **schema-verified only** | In-Repo: `AGENTS.md`<br>Ghost: `~/.config/zed/AGENTS.md` (or `%APPDATA%\Zed\AGENTS.md`) | **schema-verified only** | None (Zed loads context servers via `context_servers` and instructions from `AGENTS.md`, but has no session-start hook engine).<br>*Source:* [Zed Context Servers Docs](https://zed.dev/docs/assistant/context-servers) | **unsupported** |
| **Cline / Roo Code** | Global: `globalStorage/*/settings/cline_mcp_settings.json`<br>Key: `mcpServers` | **schema-verified only** | In-Repo: `.clinerules/`<br>Ghost: *None* (no standard global rules file) | **unsupported** (requires `--in-repo`) | None (Cline and Roo Code provide rules via project rules panel, but no automated session lifecycle hooks).<br>*Source:* [Cline Docs](https://cline.bot) | **unsupported** |
| **Antigravity** | `~/.gemini/config/mcp_config.json`<br>Key: `mcpServers` | **schema-verified only** | In-Repo: `GEMINI.md`, `AGENTS.md`, `.agents/rules/*.md`<br>Ghost: *None* (standalone rule files in `~/.gemini/antigravity/rules/` are NOT loaded; see plugin doc quote below) | **unsupported** (requires `--in-repo` or plugin) | None (Antigravity supports directory-based rules and slash commands, but has no lifecycle hook engine).<br>*Source:* [Antigravity Customizations Docs](C:\Users\Administrator\.gemini\antigravity\builtin\skills\agy-customizations\SKILL.md) | **unsupported** |

### 🔍 Antigravity & Windsurf Local Rules Verification

1. **Antigravity Rules Mechanism:**
   Verified directly against the local documentation under `~/.gemini/antigravity/builtin/skills/agy-customizations/SKILL.md` (lines 48–55):
   > **Directory & Project Rules (Hierarchical):**
   > - Paths: `GEMINI.md`, `AGENTS.md`, `.agents/rules/*.md`
   > - As you open or edit files, the agent walks up from the file's directory to the repository root, loading all rules it finds.
   > **Global Configuration (Machine-Local):**
   > - Path: `~/.gemini/config/`
   
   And `agy-customizations/docs/rules.md` (lines 12–15):
   > **Directory-Based Rules (`GEMINI.md` / `AGENTS.md`):** Placed directly in any directory. The system walks up from the current working directory to the repository root and loads these files.

   **Can an Antigravity Plugin carry rules?**
   Yes. Quoting verbatim from local documentation `~/.gemini/antigravity/builtin/skills/plugin/SKILL.md` (lines 197–212):
   > ```text
   > ~/.gemini/config/plugins/<name>/
   > ├── plugin.json       # required
   > ├── README.md         # user-facing docs; never read by the agent
   > ├── mcp_config.json   # optional, same format as the user's own
   > ├── hooks.json        # optional
   > ├── assets/logo.svg   # optional
   > ├── skills/<skill>/SKILL.md
   > ├── agents/<agent>.md
   > └── rules/AGENTS.md
   > ```
   > *Write the inner customizations yourself — the `SKILL.md`, the agent markdown, the rules, the MCP config. Do not hand that back to the user as a follow-up. Rules in a plugin's `rules/AGENTS.md` are plain markdown with no frontmatter and are always on while the plugin is enabled.*

   *Conclusion:* Antigravity does **not** discover or load standalone markdown rules from `~/.gemini/antigravity/rules/learnloop.md`. Rules are strictly directory-based (`GEMINI.md` / `AGENTS.md` in the repo) or bundled as plugins in `~/.gemini/config/plugins/<name>/rules/AGENTS.md`. In Ghost Mode, Antigravity receives the MCP server configuration (`~/.gemini/config/mcp_config.json`), while companion rules require `--in-repo` (or packaging as an Antigravity plugin).

2. **Windsurf Global Rules Mechanism:**
   Verified against Windsurf Cascade documentation:
   > **Global Rules (`global_rules.md`):** Stored globally at `~/.codeium/windsurf/memories/global_rules.md`. Acts as universal constitution for the Cascade AI assistant across all workspaces.
   
   *Conclusion:* Ghost Mode successfully reaches Windsurf via `~/.codeium/windsurf/memories/global_rules.md`.

3. **Zed Rules Mechanism:**
   Verified against Zed Assistant documentation (`https://zed.dev/docs/assistant/context-servers`):
   > **Personal Instructions:** Stored at `~/.config/zed/AGENTS.md` (or `%APPDATA%\Zed\AGENTS.md` on Windows).
   > **Project Instructions Fallback Order:** `.rules` -> `.cursorrules` -> `.windsurfrules` -> `.clinerules` -> `.github/copilot-instructions.md` -> `AGENTS.md` -> `CLAUDE.md` -> `GEMINI.md`.
   
   *Conclusion:* Zed reads `AGENTS.md` from its user config directory or the workspace root. Zed has no session-start hook mechanism.

---

## 📋 JSON Schemas Per Host

### Cursor, Claude Desktop, Windsurf, Cline/Roo (and Antigravity)
```json
{
  "mcpServers": {
    "learnloop": {
      "command": "learnloop",
      "args": ["serve"]
    }
  }
}
```

### VS Code Copilot (`mcp.json`)
```json
{
  "servers": {
    "learnloop": {
      "type": "stdio",
      "command": "learnloop",
      "args": ["serve"]
    }
  }
}
```

### Zed (`settings.json`)
```json
{
  "context_servers": {
    "learnloop": {
      "command": {
        "path": "learnloop",
        "args": ["serve"]
      }
    }
  }
}
```

---

## ⚠️ VS Code Ghost Mode Notice

VS Code Copilot has **no reliable user-level instruction file** that is loaded globally.
In ghost mode, `learnloop init` writes the MCP entry to `%APPDATA%\Code\User\mcp.json`
(so the 4 tools appear in Copilot chat), but **does not write any rules file**.

To install the rules, use `--in-repo`:
```bash
learnloop init --ide vscode --in-repo
# Writes: .vscode/mcp.json + .github/copilot-instructions.md
```

---

## 🎯 Detection Order

`learnloop init` detects your IDE in this order:

1. **Environment signals** (checked first, most reliable):
   - `CURSOR_TRACE_ID` or `CURSOR_VERSION` → Cursor
   - `WINDSURF_VERSION` → Windsurf
   - `ANTIGRAVITY_AGENT` → Antigravity
   - `TERM_PROGRAM=vscode` or `VSCODE_PID` → VS Code
   - `TERM_PROGRAM=zed` or `ZED_TERM` → Zed
   - `CLAUDE_CODE` or `CLAUDE_PROJECT_DIR` → Claude Code

2. **Project marker files** (fallback, in priority order):
   - `.cursor/` or `.cursorrules` → Cursor *(preferred over `.vscode` when both exist)*
   - `.vscode/` → VS Code
   - `.windsurf/` or `.windsurfrules` → Windsurf
   - `CLAUDE.md` → Claude
   - `.zed/` → Zed
   - `AGENTS.md` or `GEMINI.md` → Agents

3. **No signals detected**: print "couldn't detect IDE; pass `--ide <name>`" and exit with
   code 1. No silent default.

> [!NOTE]
> `"code" in cwd` is **not** a valid IDE signal and was removed. Almost every Cursor project
> also has `.vscode/` — the env-first order resolves this correctly.

---

## 🔧 Explicit Overrides

```bash
# Target a specific IDE
learnloop init --ide cursor
learnloop init --ide vscode
learnloop init --ide windsurf
learnloop init --ide claude
learnloop init --ide zed
learnloop init --ide agents

# Store in repo instead of global user config
learnloop init --in-repo

# Configure all IDEs at once (requires --in-repo)
learnloop init --all --in-repo

# Force overwrite
learnloop init --force
```

---

## 🎮 Two-Plane Architecture

LearnLoop splits into two independent planes:

| Plane | What it does | What triggers it |
|-------|-------------|------------------|
| **Capture** | Records commits, reconciles intents, computes staleness, writes `BRIEFING.md` | git hook, CLI, daemon watcher, `/api/record-commit` |
| **Dialogue MCP** | Tour, review, interview, explain-back, register concept | User request in IDE chat, MCP prompt |

**You do not need an open chat session for commits to be captured.**

---

## 💾 Storage Architecture & Paths

LearnLoop adheres to a 100% local-first, zero-telemetry architecture:

| Component | Default Storage Path | Environment Override |
|-----------|----------------------|----------------------|
| **Base Data Directory** | `~/.learnloop/` | `LEARNLOOP_DATA_DIR` |
| **SQLite Database** | `~/.learnloop/learnloop.db` | `LEARNLOOP_DB` (or `.learn/learnloop.db` in `--in-repo` mode) |
| **Ghost Workspaces** | `~/.learnloop/workspaces/<project-slug-hash>/` | Isolated queues, journals, and logs |
| **Post-Commit Hook Log** | `~/.learnloop/hook.log` | Background commit trigger log |
| **Daemon PID & Logs** | `~/.learnloop/learnloop.pid`, `daemon.log` | Local background process tracking |

---

## ❓ Troubleshooting

**MCP server not responding in IDE?**
1. Restart your editor so it reloads the MCP config.
2. Run `learnloop doctor` to verify SQLite, hook, and stdio config for the detected IDE.
3. Verify `learnloop` is on your PATH: `where learnloop` (Windows) or `which learnloop` (Unix).

**Want to re-run or force overwrite?**
```bash
learnloop init --force
```

**Using an external terminal?**
No env signals will be set. Pass the target explicitly:
```bash
learnloop init --ide cursor
```
