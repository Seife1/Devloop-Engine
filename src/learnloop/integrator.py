#!/usr/bin/env python3
"""
LearnLoop Universal Integration System
Makes LearnLoop tools available in ANY IDE/terminal without manual file copying.
"""

import os
import re
import sys

if sys.platform == "win32":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import json
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple
import argparse
import subprocess

class LearnLoopIntegrator:
    """Universal integration for all IDEs and terminals."""
    
    def __init__(self, project_root: Optional[Path] = None, in_repo: bool = False):
        from learnloop.config import get_workspace_storage_dir

        self.project_root = Path(project_root) if project_root else Path.cwd()
        self.in_repo = in_repo
        self.quiet = False
        self.integrated_paths: list[Path] = []
        self.notices: list[str] = []
        self.learnloop_dir = get_workspace_storage_dir(self.project_root)
        self.integrations_dir = Path(__file__).parent / "integrations"
        
        self._refresh_ide_configs()

    def _log(self, msg: str) -> None:
        if not getattr(self, "quiet", False):
            print(msg)

    def _notice(self, msg: str) -> None:
        """Record a user-facing notice. Unlike _log, it is returned from run() even when quiet,
        so `learnloop init` can show it (e.g. an editor that could not receive rules)."""
        if msg not in self.notices:
            self.notices.append(msg)
        self._log(f"  ℹ️  {msg}")

    def _refresh_ide_configs(self) -> None:
        """Refresh IDE configuration paths according to Ghost Mode vs In-Repo Mode."""
        if self.in_repo:
            self.ide_configs = {
                "vscode": [
                    self.project_root / ".vscode" / "mcp.json",
                    self.project_root / ".github" / "copilot-instructions.md",
                ],
                "cursor": [
                    self.project_root / ".cursorrules",
                    self.project_root / ".cursor" / "mcp.json",
                ],
                "claude": [
                    self.project_root / "CLAUDE.md",
                ],
                "windsurf": [
                    self.project_root / ".windsurfrules",
                    self.project_root / ".windsurf" / "mcp_config.json",
                ],
                "zed": [
                    self.project_root / ".zed" / "settings.json",
                ],
                "agents": [
                    self.project_root / "AGENTS.md",
                    self.project_root / "GEMINI.md",
                ],
                "any": [self.project_root / ".learnloop_rules.md"]
            }
        else:
            self.ide_configs = {
                "vscode": self._get_vscode_user_mcp_paths(),
                "cursor": [self._get_cursor_global_config_path(), self._get_cursor_global_rules_path()],
                "claude": [p for p in [self._get_claude_desktop_config_path(), self._get_claude_global_rules_path()] if p],
                "windsurf": [self._get_windsurf_global_config_path(), self._get_windsurf_global_rules_path()],
                "zed": [self._get_zed_global_config_path()],
                "agents": [self._get_antigravity_global_config_path()],
                "any": []
            }

    @staticmethod
    def _get_vscode_user_mcp_paths() -> List[Path]:
        """Return platform-specific user mcp.json paths for VS Code and Insiders."""
        paths = []
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            if appdata:
                paths.append(Path(appdata) / "Code" / "User" / "mcp.json")
                paths.append(Path(appdata) / "Code - Insiders" / "User" / "mcp.json")
            else:
                paths.append(Path.home() / "AppData" / "Roaming" / "Code" / "User" / "mcp.json")
        elif sys.platform == "darwin":
            paths.append(Path.home() / "Library" / "Application Support" / "Code" / "User" / "mcp.json")
            paths.append(Path.home() / "Library" / "Application Support" / "Code - Insiders" / "User" / "mcp.json")
        else:
            xdg = os.environ.get("XDG_CONFIG_HOME")
            base = Path(xdg) if xdg else Path.home() / ".config"
            paths.append(base / "Code" / "User" / "mcp.json")
            paths.append(base / "Code - Insiders" / "User" / "mcp.json")
        return paths

    @staticmethod
    def _get_vscode_user_settings_paths() -> List[Path]:
        """Return platform-specific user settings paths for VS Code and Insiders (legacy cleanup)."""
        paths = []
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            if appdata:
                paths.append(Path(appdata) / "Code" / "User" / "settings.json")
                paths.append(Path(appdata) / "Code - Insiders" / "User" / "settings.json")
            else:
                paths.append(Path.home() / "AppData" / "Roaming" / "Code" / "User" / "settings.json")
        elif sys.platform == "darwin":
            paths.append(Path.home() / "Library" / "Application Support" / "Code" / "User" / "settings.json")
            paths.append(Path.home() / "Library" / "Application Support" / "Code - Insiders" / "User" / "settings.json")
        else:
            xdg = os.environ.get("XDG_CONFIG_HOME")
            base = Path(xdg) if xdg else Path.home() / ".config"
            paths.append(base / "Code" / "User" / "settings.json")
            paths.append(base / "Code - Insiders" / "User" / "settings.json")
        return paths

    @staticmethod
    def _get_vscode_cline_mcp_paths() -> List[Path]:
        """Return platform-specific global MCP settings paths for Cline and Roo Code extensions."""
        paths = []
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            base = Path(appdata) / "Code" / "User" / "globalStorage" if appdata else Path.home() / "AppData" / "Roaming" / "Code" / "User" / "globalStorage"
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support" / "Code" / "User" / "globalStorage"
        else:
            xdg = os.environ.get("XDG_CONFIG_HOME")
            cfg = Path(xdg) if xdg else Path.home() / ".config"
            base = cfg / "Code" / "User" / "globalStorage"

        paths.append(base / "rooveterinaryinc.roo-cline" / "settings" / "cline_mcp_settings.json")
        paths.append(base / "saoudrizwan.claude-dev" / "settings" / "cline_mcp_settings.json")
        return paths

    @staticmethod
    def _get_vscode_copilot_instructions_path() -> Path:
        """Return user-level global VS Code Copilot instructions file path."""
        return Path.home() / ".copilot" / "instructions" / "learnloop.instructions.md"

    @staticmethod
    def _get_vscode_learnloop_instructions_path() -> Path:
        """Return user-level fallback LearnLoop instructions file path for VS Code."""
        return Path.home() / ".learnloop" / "rules" / "learnloop.instructions.md"

    @staticmethod
    def _uninstall_vscode_copilot_locations(config_path: Path) -> bool:
        """Remove LearnLoop entries from chat.instructionsFilesLocations in VS Code settings.json."""
        try:
            if not config_path.exists():
                return False
            data = json.loads(config_path.read_text(encoding="utf-8"))
            locs = data.get("chat.instructionsFilesLocations")
            if not isinstance(locs, dict):
                return False

            targets = {
                str(Path.home() / ".copilot" / "instructions"),
                str(Path.home() / ".learnloop" / "rules"),
                "~/.learnloop/rules",
            }

            copilot_dir = Path.home() / ".copilot" / "instructions"
            other_copilot_files = []
            if copilot_dir.exists():
                other_copilot_files = [f for f in copilot_dir.iterdir() if f.name != "learnloop.instructions.md"]
            if not other_copilot_files:
                targets.add("~/.copilot/instructions")

            modified = False
            for target in targets:
                if target in locs:
                    del locs[target]
                    modified = True

            if modified:
                data["chat.instructionsFilesLocations"] = locs
                config_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                return True
        except Exception:
            pass
        return False

    @staticmethod
    def _get_cursor_global_config_path() -> Path:
        """Return user-level global Cursor MCP configuration path."""
        return Path.home() / ".cursor" / "mcp.json"

    @staticmethod
    def _get_cursor_global_rules_path() -> Path:
        """Return user-level global Cursor rules path."""
        return Path.home() / ".cursor" / "rules" / "learnloop.mdc"

    @staticmethod
    def _get_windsurf_global_config_path() -> Path:
        """Return user-level global Windsurf MCP configuration path."""
        return Path.home() / ".codeium" / "windsurf" / "mcp_config.json"

    @staticmethod
    def _get_windsurf_global_rules_path() -> Path:
        """Return user-level global Windsurf rules path in Cascade memories."""
        return Path.home() / ".codeium" / "windsurf" / "memories" / "global_rules.md"

    @staticmethod
    def _get_zed_global_config_path() -> Path:
        """Return user-level global Zed configuration path.
        
        Verified against Zed documentation: https://zed.dev/docs/assistant/context-servers
        """
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            if appdata:
                return Path(appdata) / "Zed" / "settings.json"
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg) if xdg else Path.home() / ".config"
        return base / "zed" / "settings.json"

    @classmethod
    def _get_zed_global_rules_path(cls) -> Path:
        """Zed Agent loads ~/.config/zed/AGENTS.md (Windows: %APPDATA%\\Zed\\AGENTS.md) as personal
        instructions. Verified against https://zed.dev/docs/ai/instructions"""
        return cls._get_zed_global_config_path().parent / "AGENTS.md"

    @staticmethod
    def _get_claude_desktop_config_path() -> Optional[Path]:
        """Return the platform-specific config path for Claude Desktop."""
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            return Path(appdata) / "Claude" / "claude_desktop_config.json" if appdata else None
        elif sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        else:
            return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"

    @staticmethod
    def _get_claude_global_rules_path() -> Path:
        """Return user-level global Claude Code rules path."""
        return Path.home() / ".claude" / "CLAUDE.md"

    @staticmethod
    def _get_cursor_global_hooks_path() -> Path:
        """Return user-level global Cursor hooks path.
        
        Verified against Cursor documentation: https://docs.cursor.com/agent/hooks
        """
        return Path.home() / ".cursor" / "hooks.json"

    @staticmethod
    def _get_claude_global_settings_path() -> Path:
        """Return user-level global Claude Code settings path.
        
        Verified against Claude Code documentation: https://docs.anthropic.com/en/docs/claude-code/hooks
        """
        return Path.home() / ".claude" / "settings.json"

    @staticmethod
    def _get_antigravity_global_config_path() -> Path:
        """Return user-level global Antigravity MCP configuration path.
        
        Verified against Antigravity documentation: https://antigravity.google/docs/mcp
        """
        return Path.home() / ".gemini" / "config" / "mcp_config.json"

    @staticmethod
    def _get_antigravity_global_rules_path() -> Path:
        """Return user-level global Antigravity rules path."""
        return Path.home() / ".gemini" / "antigravity" / "rules" / "learnloop.md"

    @staticmethod
    def _get_agents_global_rule_paths() -> List[Path]:
        """Return user-level global rules paths for Antigravity and Gemini CLI agents."""
        return [
            Path.home() / ".gemini" / "antigravity" / "rules" / "learnloop.md",
            Path.home() / ".gemini" / "rules" / "learnloop.md",
        ]

    def detect_ide_status(self) -> Dict[str, Dict[str, Any]]:
        """Return rich detection status for each supported IDE."""
        cursor_detected = (
            (self.project_root / ".cursor").exists()
            or (self.project_root / ".cursorrules").exists()
            or (Path.home() / ".cursor").exists()
            or bool(shutil.which("cursor"))
            or (sys.platform == "win32" and (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "cursor").exists())
        )

        vscode_detected = (
            (self.project_root / ".vscode").exists()
            or (Path.home() / ".vscode").exists()
            or bool(shutil.which("code"))
            or (sys.platform == "win32" and (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Microsoft VS Code").exists())
        )

        windsurf_detected = (
            (self.project_root / ".windsurf").exists()
            or (self.project_root / ".windsurfrules").exists()
            or (Path.home() / ".codeium" / "windsurf").exists()
            or bool(shutil.which("windsurf"))
            or (sys.platform == "win32" and (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Windsurf").exists())
        )

        claude_cfg = self._get_claude_desktop_config_path()
        claude_detected = (
            (self.project_root / "CLAUDE.md").exists()
            or (claude_cfg is not None and claude_cfg.parent.exists())
            or bool(shutil.which("claude"))
        )

        zed_detected = (
            (self.project_root / ".zed").exists()
            or (Path.home() / ".config" / "zed").exists()
            or bool(shutil.which("zed"))
            or (sys.platform == "win32" and (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Zed").exists())
        )

        agents_detected = (
            (self.project_root / "AGENTS.md").exists()
            or (self.project_root / "GEMINI.md").exists()
            or (Path.home() / ".gemini").exists()
        )

        return {
            "cursor": {
                "name": "Cursor",
                "desc": "Configures MCP in mcp.json and rules in learnloop.mdc",
                "detected": cursor_detected,
                "badge": "Detected" if cursor_detected else "Available",
            },
            "vscode": {
                "name": "VS Code",
                "desc": "Configures MCP in mcp.json (servers key)",
                "detected": vscode_detected,
                "badge": "Detected" if vscode_detected else "Available",
            },
            "windsurf": {
                "name": "Windsurf",
                "desc": "Generates .windsurfrules and configures MCP",
                "detected": windsurf_detected,
                "badge": "Detected" if windsurf_detected else "Available",
            },
            "claude": {
                "name": "Claude Desktop & Code",
                "desc": "Configures claude_desktop_config.json and CLAUDE.md",
                "detected": claude_detected,
                "badge": "Detected" if claude_detected else "Available",
            },
            "zed": {
                "name": "Zed",
                "desc": "Configures MCP in settings.json (context_servers key)",
                "detected": zed_detected,
                "badge": "Detected" if zed_detected else "Available",
            },
            "agents": {
                "name": "Antigravity & Universal AI Agents",
                "desc": "Configures ~/.gemini/config/mcp_config.json and rules",
                "detected": agents_detected,
                "badge": "Recommended",
            },
        }

    def detect_active_ide(self) -> Optional[str]:
        """Detect the exact IDE hosting the current terminal session, or project marker.
        
        Detection order:
        1. Environment signals first (CURSOR_TRACE_ID, WINDSURF_VERSION, ANTIGRAVITY_AGENT, VSCODE_PID, ZED_TERM, CLAUDE_CODE).
        2. Project marker files: if both .cursor/.cursorrules and .vscode exist, prefer Cursor.
        3. Never use 'code' in cwd heuristic.
        4. With no signals, return None (do not guess VS Code or agents).
        """
        env = os.environ
        term = env.get("TERM_PROGRAM", "").lower()

        # 1. Cursor terminal (env signals)
        if "CURSOR_TRACE_ID" in env or "CURSOR_VERSION" in env or term == "cursor":
            return "cursor"

        # 2. Windsurf terminal (env signals)
        if "WINDSURF_VERSION" in env or term == "windsurf":
            return "windsurf"

        # 3. Antigravity IDE terminal (VS Code fork - must precede VS Code checks)
        if "ANTIGRAVITY_AGENT" in env or "ANTIGRAVITY_VSCODE_HOST" in env:
            return "agents"

        # 4. Zed terminal
        if "ZED_TERM" in env or term == "zed":
            return "zed"

        # 5. Claude Code terminal
        if "CLAUDE_CODE" in env or "CLAUDE_PROJECT_DIR" in env:
            return "claude"

        # 6. VS Code terminal (checked AFTER Cursor, Windsurf, and Antigravity forks)
        if "VSCODE_PID" in env or term == "vscode":
            return "vscode"

        # 7. Project-level marker files
        # When both .cursor/.cursorrules and .vscode exist, prefer Cursor
        if (self.project_root / ".cursor").exists() or (self.project_root / ".cursorrules").exists():
            return "cursor"
        if (self.project_root / ".vscode").exists():
            return "vscode"
        if (self.project_root / ".windsurf").exists() or (self.project_root / ".windsurfrules").exists():
            return "windsurf"
        if (self.project_root / "CLAUDE.md").exists():
            return "claude"
        if (self.project_root / ".zed").exists():
            return "zed"
        if (self.project_root / "AGENTS.md").exists() or (self.project_root / "GEMINI.md").exists():
            return "agents"

        return None

    def detect_ide(self) -> List[str]:
        """Detect the specific active IDE for this terminal or project.
        
        Returns only the active IDE, or an empty list if no signals were detected.
        """
        active = self.detect_active_ide()
        if active:
            return [active]
        return []

    @staticmethod
    def _resolve_command() -> str:
        """Resolve the safest executable command or path for the MCP server across OS platforms."""
        bin_name = "learnloop.exe" if sys.platform == "win32" else "learnloop"
        custom_bin = Path.home() / ".learnloop" / "bin" / bin_name
        try:
            if custom_bin.exists():
                return str(custom_bin)
        except (OSError, PermissionError):
            pass

        try:
            which_bin = shutil.which("learnloop")
            if which_bin:
                return which_bin
        except Exception:
            pass

        try:
            local_bin = Path.home() / ".local" / "bin" / bin_name
            if local_bin.exists():
                return str(local_bin)
        except (OSError, PermissionError):
            pass

        return "learnloop"

    @staticmethod
    def _resolve_codegraph_command() -> Optional[Tuple[str, List[str]]]:
        """Resolve the safest executable command and arguments for the CodeGraph MCP server.
        
        Returns a tuple of (command, args), or None if CodeGraph is not available.
        Only an installed binary is registered. Locations checked in order:
        1. PATH lookup via shutil.which('codegraph')
        2. User local bundle in ~/.codegraph/bin/codegraph[.exe]
        """
        # 1. PATH lookup
        try:
            which_bin = shutil.which("codegraph")
            if which_bin:
                return (which_bin, ["serve", "--mcp"])
        except Exception:
            pass

        # 2. Standalone install directory (~/.codegraph/bin)
        bin_name = "codegraph.exe" if sys.platform == "win32" else "codegraph"
        custom_bin = Path.home() / ".codegraph" / "bin" / bin_name
        try:
            if custom_bin.exists():
                return (str(custom_bin), ["serve", "--mcp"])
        except (OSError, PermissionError):
            pass

        return None

    @property
    def codegraph_available(self) -> bool:
        """Check if a CodeGraph binary is installed."""
        return self._resolve_codegraph_command() is not None

    def get_codegraph_mcp_config(self, ide: str) -> Optional[Dict[str, Any]]:
        """Get CodeGraph stdio MCP configuration schema for a specific IDE.
        
        Returns None if CodeGraph is not installed or available on this system.
        """
        cg_resolved = self._resolve_codegraph_command()
        if not cg_resolved:
            return None

        cmd, args = cg_resolved

        if ide == "vscode":
            # VS Code Copilot mcp.json format: key is 'servers', type is 'stdio'
            return {
                "servers": {
                    "codegraph": {
                        "type": "stdio",
                        "command": cmd,
                        "args": args,
                    }
                }
            }
        elif ide == "zed":
            # Zed settings.json format: key is 'context_servers', nested command object
            return {
                "context_servers": {
                    "codegraph": {
                        "command": {
                            "path": cmd,
                            "args": args,
                        }
                    }
                }
            }
        else:
            # Cursor, Claude Desktop, Windsurf, Antigravity, Cline, Roo: key is 'mcpServers', flat stdio
            return {
                "mcpServers": {
                    "codegraph": {
                        "command": cmd,
                        "args": args,
                    }
                }
            }

    def get_mcp_config(self, ide: str) -> Dict[str, Any]:
        """Get exact stdio MCP configuration schema for a specific IDE.
        
        Enforces one transport (stdio only, 'learnloop serve') and one schema per host.
        Never builds hybrid objects mixing command with url.
        """
        cmd = self._resolve_command()

        if ide == "vscode":
            # VS Code Copilot mcp.json format: key is 'servers', type is 'stdio'
            return {
                "servers": {
                    "learnloop": {
                        "type": "stdio",
                        "command": cmd,
                        "args": ["serve"],
                    }
                }
            }
        elif ide == "zed":
            # Zed settings.json format: key is 'context_servers', nested command object
            return {
                "context_servers": {
                    "learnloop": {
                        "command": {
                            "path": cmd,
                            "args": ["serve"],
                        }
                    }
                }
            }
        else:
            # Cursor, Claude Desktop, Windsurf, Antigravity, Cline, Roo: key is 'mcpServers', flat stdio
            return {
                "mcpServers": {
                    "learnloop": {
                        "command": cmd,
                        "args": ["serve"],
                    }
                }
            }

    CANONICAL_RULES: str = """## LearnLoop (learning companion)

You are paired with a learner who builds with AI and must be able to defend their codebase. Follow these in-chat rules:

1. **Before implementing meaningful work**: call `track_intent(action="start_session", summary="...", files=[...])`.
2. **When choosing among real technical alternatives**: call `track_intent(action="log_decision", choice="...", alternatives=[...], tradeoffs="...")`.
3. **After creating a component or fixing a subtle bug**: call `manage_knowledge(action="register", key="...", title="...", kind="...", band="...", files=[...], summary="...")`.
4. **When the user asks for a tour, review, or interview**: call the corresponding MCP prompt or matching tool (`explore_project`, `manage_reviews`); never invent a parallel protocol.
5. **Never grade an explain-back without a stored user answer**: call `manage_knowledge(action="prompt")` to ask, wait for `manage_knowledge(action="answer")`, then grade via `manage_knowledge(action="explain")`.
6. **One concept per question**: never ask compound or multi-part questions during review or interview.
7. **Ground truth in code**: external claims (e.g. third-party SLAs) are general knowledge, not from this repo, and must never drive scores.
8. **Authoritative Guide**: read MCP resource `learnloop://instructions/current` or call `explore_project(action="guidance")`.
9. **Code lookup**: if a `codegraph_explore` tool is available, call it before grep or reading files to find or understand code; fall back to normal tools if it reports the project is not indexed.
"""

    HOST_CAPABILITY_SUPPORT: dict[str, dict[str, str]] = {
        "cursor": {
            "mcp": "verified on a real machine",
            "rules": "schema-verified only",
            "hook": "schema-unverified",
        },
        "vscode": {
            "mcp": "schema-verified only",
            "rules": "docs-verified (user-level Copilot instructions file)",
            "hook": "unsupported",
        },
        "claude": {
            "mcp": "schema-verified only",
            "rules": "schema-verified only",
            "hook": "schema-verified only",
        },
        "windsurf": {
            "mcp": "schema-verified only",
            "rules": "schema-verified only",
            "hook": "unsupported",
        },
        "zed": {
            "mcp": "schema-verified only",
            "rules": "schema-verified only",
            "hook": "unsupported",
        },
        "agents": {
            "mcp": "schema-verified only",
            "rules": "unsupported",
            "hook": "unsupported",
        },
        "cline": {
            "mcp": "schema-verified only",
            "rules": "unsupported",
            "hook": "unsupported",
        },
        "roo": {
            "mcp": "schema-verified only",
            "rules": "unsupported",
            "hook": "unsupported",
        },
    }

    HOST_SUPPORT_LEVELS: dict[str, str] = {
        "cursor": "verified on a real machine",
        "vscode": "schema-verified only",
        "claude": "schema-verified only",
        "windsurf": "schema-verified only",
        "zed": "schema-verified only",
        "agents": "schema-verified only",
        "cline": "schema-verified only",
        "roo": "schema-verified only",
    }

    def rules_locations(self, ide: str) -> List[Path]:
        """Files where LearnLoop's companion rules may live for an editor (global, then in-repo).

        Used by `learnloop doctor` to tell whether an agent in that editor will actually be told how
        to use the tools. Returns [] for editors with no known rules location."""
        root = self.project_root
        table: Dict[str, List[Path]] = {
            "vscode": [self._get_vscode_copilot_instructions_path(), root / ".github" / "copilot-instructions.md"],
            "cursor": [self._get_cursor_global_rules_path(), root / ".cursor" / "rules" / "learnloop.mdc", root / ".cursorrules"],
            "claude": [self._get_claude_global_rules_path(), root / "CLAUDE.md"],
            "windsurf": [self._get_windsurf_global_rules_path(), root / ".windsurfrules"],
            "zed": [self._get_zed_global_rules_path(), root / "AGENTS.md"],
            "agents": [root / "AGENTS.md", root / "GEMINI.md"],
        }
        return table.get(ide.lower(), [])

    def rules_installed(self, ide: str) -> Optional[Path]:
        """Return the first rules file containing LearnLoop's rules for this editor, else None."""
        for path in self.rules_locations(ide):
            try:
                if path.exists() and "LearnLoop" in path.read_text(encoding="utf-8"):
                    return path
            except OSError:
                continue
        return None

    def generate_rules_content(self, ide: str = "generic") -> str:
        """Generate canonical LearnLoop rule content."""
        return self.CANONICAL_RULES.strip()

    def generate_copilot_instructions_content(self) -> str:
        """Generate VS Code Copilot instructions markdown with applyTo frontmatter."""
        return f"---\napplyTo: \"**\"\n---\n\n{self.CANONICAL_RULES.strip()}\n"

    def integrate_ide(self, ide: str, force: bool = False) -> bool:
        """Integrate LearnLoop with specific IDE."""
        self._log(f"Integrating with {ide.upper()}...")

        if ide == "agents":
            return self._integrate_agents_rules(force)
        
        if ide == "claude":
            return self._integrate_claude(force)

        if ide == "cursor":
            return self._integrate_cursor(force)

        if ide == "windsurf":
            return self._integrate_windsurf(force)
        
        if ide == "vscode":
            return self._integrate_vscode(force)

        if ide == "zed":
            return self._integrate_zed(force)
        
        config_paths = self.ide_configs.get(ide, [])
        for config_path in config_paths:
            if not config_path.parent.exists():
                config_path.parent.mkdir(parents=True, exist_ok=True)
            if ide == "any":
                success = self._integrate_generic_rules(config_path, force)
            else:
                success = self._integrate_json_config(config_path, ide, force)
            
            if success:
                self.integrated_paths.append(config_path)
                self._log(f"  ✅ Integrated: {config_path}")
                return True
        
        self._log(f"  ❌ No suitable config location found for {ide}")
        return False

    def _integrate_vscode(self, force: bool) -> bool:
        """Integrate VS Code MCP configuration (mcp.json, servers key)."""
        if self.in_repo:
            # In-repo mode: .vscode/mcp.json (servers key) and .github/copilot-instructions.md
            mcp_path = self.project_root / ".vscode" / "mcp.json"
            try:
                self._integrate_json_config(mcp_path, "vscode", force)
                self.integrated_paths.append(mcp_path)
                self._log(f"  ✅ Integrated in-repo MCP: {mcp_path}")
            except Exception as exc:
                self._log(f"  ⚠️ Could not write in-repo VS Code MCP: {exc}")

            in_repo_copilot = self.project_root / ".github" / "copilot-instructions.md"
            self._write_rule_file(in_repo_copilot, self.CANONICAL_RULES.strip(), force)
            self.integrated_paths.append(in_repo_copilot)
            return True

        # Ghost Mode: Write to global user mcp.json (NOT settings.json)
        user_mcp_paths = self._get_vscode_user_mcp_paths()
        target_path = user_mcp_paths[0]
        for p in user_mcp_paths:
            if p.exists() or p.parent.exists():
                target_path = p
                break

        success = False
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            self._integrate_json_config(target_path, "vscode", force)
            self.integrated_paths.append(target_path)
            self._log(f"  ✅ Integrated global user MCP (Ghost Mode): {target_path}")
            success = True
        except Exception as exc:
            self._log(f"  ⚠️ Could not write to VS Code user mcp.json {target_path}: {exc}")

        # Also configure Cline / Roo global MCP if those extensions are present
        for cline_p in self._get_vscode_cline_mcp_paths():
            if cline_p.parent.exists():
                try:
                    self._integrate_json_config(cline_p, "cline", force)
                    self.integrated_paths.append(cline_p)
                    self._log(f"  ✅ Integrated global Cline/Roo MCP: {cline_p}")
                    success = True
                except Exception:
                    pass

        # User-level Copilot instructions. ~/.copilot/instructions is one of VS Code's default
        # chat.instructionsFilesLocations, so no settings.json change is needed (and merging that
        # object setting could drop the user's defaults). The file is owned by LearnLoop, so it is
        # rewritten whenever it differs, which keeps the rules current across upgrades.
        copilot_path = self._get_vscode_copilot_instructions_path()
        try:
            content = self.generate_copilot_instructions_content()
            copilot_path.parent.mkdir(parents=True, exist_ok=True)
            if not copilot_path.exists() or copilot_path.read_text(encoding="utf-8") != content:
                copilot_path.write_text(content, encoding="utf-8")
            self.integrated_paths.append(copilot_path)
            self._log(f"  ✅ Integrated Copilot instructions (Ghost Mode): {copilot_path}")
            self._notice(
                "VS Code: rules apply to Copilot chat requests that include a file. "
                "Restart VS Code, then enable the learnloop tools in the Chat tools picker."
            )
        except OSError as exc:
            self._notice(
                f"VS Code: could not write Copilot instructions ({exc}). "
                "Run `learnloop init --ide vscode --in-repo` to put the rules in .github/ instead."
            )
        return success

    def _integrate_agents_rules(self, force: bool) -> bool:
        """Integrate universal agent rules (AGENTS.md, GEMINI.md) and Antigravity MCP config."""
        rules = self.generate_rules_content("agents")
        if self.in_repo:
            for filename in ("AGENTS.md", "GEMINI.md"):
                p = self.project_root / filename
                self._write_rule_file(p, rules, force)
                self.integrated_paths.append(p)
            return True

        # Ghost Mode: Antigravity MCP config (~/.gemini/config/mcp_config.json)
        # Antigravity ghost writes happen only if ~/.gemini already exists
        gemini_dir = Path.home() / ".gemini"
        success = False
        if gemini_dir.exists():
            ag_mcp = self._get_antigravity_global_config_path()
            try:
                ag_mcp.parent.mkdir(parents=True, exist_ok=True)
                self._integrate_json_config(ag_mcp, "agents", force)
                self.integrated_paths.append(ag_mcp)
                self._log(f"  ✅ Integrated global Antigravity MCP config: {ag_mcp}")
                success = True
            except Exception as exc:
                self._log(f"  ⚠️ Could not write Antigravity MCP config to {ag_mcp}: {exc}")

            # Notice: Antigravity loads rules only from project files or plugins
            self._notice(
                "Antigravity only loads rules from project files (GEMINI.md, AGENTS.md) or plugins, so no "
                "global rules were installed. Run `learnloop init --ide agents --in-repo` to add them to this project."
            )
        else:
            self._log("  ℹ️  Skipped Antigravity ghost config: ~/.gemini does not exist")

        return success

    def _integrate_claude_hook(self, force: bool = False) -> bool:
        """Integrate Claude Code SessionStart lifecycle hook.
        
        Verified against Claude Code documentation: https://docs.anthropic.com/en/docs/claude-code/hooks
        Schema:
        {
          "hooks": {
            "SessionStart": [
              {
                "matcher": "startup|resume",
                "hooks": [
                  {
                    "type": "command",
                    "command": "learnloop briefing --brief"
                  }
                ]
              }
            ]
          }
        }
        Preserves existing settings and hooks.
        """
        settings_path = self.project_root / ".claude" / "settings.json" if self.in_repo else self._get_claude_global_settings_path()
        try:
            data = {}
            if settings_path.exists() and not force:
                try:
                    data = json.loads(settings_path.read_text(encoding="utf-8"))
                except Exception:
                    data = {}

            if not isinstance(data, dict):
                data = {}

            if "hooks" not in data or not isinstance(data["hooks"], dict):
                data["hooks"] = {}

            session_start = data["hooks"].get("SessionStart")
            if not isinstance(session_start, list):
                session_start = []

            cmd_bin = self._resolve_command()
            cmd_target = f'"{cmd_bin}" briefing --brief' if " " in cmd_bin else f"{cmd_bin} briefing --brief"
            exists = False
            for entry in session_start:
                if isinstance(entry, dict) and entry.get("matcher") == "startup|resume":
                    subhooks = entry.get("hooks", [])
                    if isinstance(subhooks, list):
                        if any(isinstance(sh, dict) and "briefing --brief" in str(sh.get("command", "")) for sh in subhooks):
                            exists = True
                            break

            if not exists:
                session_start.append({
                    "matcher": "startup|resume",
                    "hooks": [
                        {
                            "type": "command",
                            "command": cmd_target
                        }
                    ]
                })

            data["hooks"]["SessionStart"] = session_start

            settings_path.parent.mkdir(parents=True, exist_ok=True)
            settings_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            self.integrated_paths.append(settings_path)
            self._log(f"  ✅ Integrated Claude Code SessionStart hook: {settings_path}")
            return True
        except Exception as exc:
            self._log(f"  ⚠️ Could not write Claude Code hook to {settings_path}: {exc}")
            return False

    def _integrate_claude(self, force: bool) -> bool:
        """Integrate Claude Desktop global config and project/global CLAUDE.md."""
        rules = self.generate_rules_content("claude")
        if self.in_repo:
            p = self.project_root / "CLAUDE.md"
            self._write_rule_file(p, rules, force)
            self.integrated_paths.append(p)
            self._integrate_claude_hook(force)
            return True

        # Global Claude Desktop app config
        desktop_cfg = self._get_claude_desktop_config_path()
        success = False
        if desktop_cfg:
            try:
                desktop_cfg.parent.mkdir(parents=True, exist_ok=True)
                self._integrate_json_config(desktop_cfg, "claude", force)
                self.integrated_paths.append(desktop_cfg)
                self._log(f"  ✅ Integrated global Claude Desktop config (Ghost Mode): {desktop_cfg}")
                success = True
            except Exception as exc:
                self._log(f"  ⚠️ Could not write Claude Desktop config: {exc}")

        # Ghost Mode: Also inject into global Claude Code CLI rules (~/.claude/CLAUDE.md)
        claude_global_rules = self._get_claude_global_rules_path()
        try:
            claude_global_rules.parent.mkdir(parents=True, exist_ok=True)
            self._write_rule_file(claude_global_rules, rules, force)
            self.integrated_paths.append(claude_global_rules)
            self._log(f"  ✅ Integrated global Claude Code rules (Ghost Mode): {claude_global_rules}")
            success = True
        except Exception as exc:
            self._log(f"  ⚠️ Could not write Claude global rules: {exc}")

        # Ghost Mode: Integrate SessionStart lifecycle hook into ~/.claude/settings.json
        if self._integrate_claude_hook(force):
            success = True

        return success

    def _integrate_cursor_hook(self, force: bool = False) -> bool:
        """Integrate Cursor agent sessionStart lifecycle hook.
        
        Verified against Cursor documentation: https://docs.cursor.com/agent/hooks
        Schema:
        {
          "version": 1,
          "hooks": {
            "sessionStart": [
              {
                "command": "learnloop briefing --brief --json"
              }
            ]
          }
        }
        Preserves existing hooks and configurations.
        """
        hook_path = self.project_root / ".cursor" / "hooks.json" if self.in_repo else self._get_cursor_global_hooks_path()
        try:
            data = {}
            if hook_path.exists() and not force:
                try:
                    data = json.loads(hook_path.read_text(encoding="utf-8"))
                except Exception:
                    data = {}

            if not isinstance(data, dict):
                data = {}

            if "version" not in data:
                data["version"] = 1

            if "hooks" not in data or not isinstance(data["hooks"], dict):
                data["hooks"] = {}

            session_start = data["hooks"].get("sessionStart")
            if not isinstance(session_start, list):
                session_start = []

            cmd_bin = self._resolve_command()
            cmd_target = f'"{cmd_bin}" briefing --brief --json' if " " in cmd_bin else f"{cmd_bin} briefing --brief --json"
            exists = False
            for entry in session_start:
                if isinstance(entry, dict) and "briefing --brief" in str(entry.get("command", "")):
                    entry["command"] = cmd_target
                    exists = True
                    break
            if not exists:
                session_start.append({"command": cmd_target})

            data["hooks"]["sessionStart"] = session_start

            hook_path.parent.mkdir(parents=True, exist_ok=True)
            hook_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            self.integrated_paths.append(hook_path)
            self._log(f"  ✅ Integrated Cursor sessionStart hook: {hook_path}")
            return True
        except Exception as exc:
            self._log(f"  ⚠️ Could not write Cursor sessionStart hook to {hook_path}: {exc}")
            return False

    def _integrate_cursor(self, force: bool) -> bool:
        """Integrate Cursor rules, MCP and lifecycle hooks."""
        rules = self.generate_rules_content("cursor")
        if self.in_repo:
            p = self.project_root / ".cursorrules"
            self._write_rule_file(p, rules, force)
            self.integrated_paths.append(p)
            cursor_mcp = self.project_root / ".cursor" / "mcp.json"
            try:
                cursor_mcp.parent.mkdir(parents=True, exist_ok=True)
                self._integrate_json_config(cursor_mcp, "cursor", force)
                self.integrated_paths.append(cursor_mcp)
            except Exception:
                pass
            self._integrate_cursor_hook(force)
            return True

        # Ghost Mode: Configure global user-level Cursor MCP
        cursor_global = self._get_cursor_global_config_path()
        success = False
        try:
            cursor_global.parent.mkdir(parents=True, exist_ok=True)
            self._integrate_json_config(cursor_global, "cursor", force)
            self.integrated_paths.append(cursor_global)
            self._log(f"  ✅ Integrated global Cursor MCP (Ghost Mode): {cursor_global}")
            success = True
        except Exception as exc:
            self._log(f"  ⚠️ Could not write Cursor global MCP: {exc}")

        # Ghost Mode: Also inject into global Cursor rules (~/.cursor/rules/learnloop.mdc)
        cursor_mdc = self._get_cursor_global_rules_path()
        try:
            cursor_mdc.parent.mkdir(parents=True, exist_ok=True)
            mdc_content = f"""---
description: "LearnLoop AI learning companion and active tracking rules"
globs: "*"
alwaysApply: true
---

{rules}"""
            cursor_mdc.write_text(mdc_content, encoding="utf-8")
            self.integrated_paths.append(cursor_mdc)
            self._log(f"  ✅ Integrated global Cursor rules (Ghost Mode): {cursor_mdc}")
            success = True
        except Exception as exc:
            self._log(f"  ⚠️ Could not write Cursor global rules: {exc}")

        # Ghost Mode: Integrate sessionStart lifecycle hook into ~/.cursor/hooks.json
        if self._integrate_cursor_hook(force):
            success = True

        return success

    def _integrate_windsurf(self, force: bool) -> bool:
        """Integrate Windsurf rules and MCP."""
        rules = self.generate_rules_content("windsurf")
        if self.in_repo:
            p = self.project_root / ".windsurfrules"
            self._write_rule_file(p, rules, force)
            self.integrated_paths.append(p)
            ws_mcp = self.project_root / ".windsurf" / "mcp_config.json"
            try:
                ws_mcp.parent.mkdir(parents=True, exist_ok=True)
                self._integrate_json_config(ws_mcp, "windsurf", force)
                self.integrated_paths.append(ws_mcp)
            except Exception:
                pass
            return True

        # Ghost Mode: Configure global Windsurf MCP
        ws_global = self._get_windsurf_global_config_path()
        success = False
        try:
            ws_global.parent.mkdir(parents=True, exist_ok=True)
            self._integrate_json_config(ws_global, "windsurf", force)
            self.integrated_paths.append(ws_global)
            self._log(f"  ✅ Integrated global Windsurf MCP (Ghost Mode): {ws_global}")
            success = True
        except Exception as exc:
            self._log(f"  ⚠️ Could not write Windsurf global MCP: {exc}")

        # Ghost Mode: Also inject into native Windsurf global memories rules
        ws_rules = self._get_windsurf_global_rules_path()
        try:
            ws_rules.parent.mkdir(parents=True, exist_ok=True)
            self._write_rule_file(ws_rules, rules, force)
            self.integrated_paths.append(ws_rules)
            self._log(f"  ✅ Integrated global Windsurf rules (Ghost Mode): {ws_rules}")
            success = True
        except Exception as exc:
            self._log(f"  ⚠️ Could not write Windsurf global rules: {exc}")

        return success

    def _integrate_zed(self, force: bool) -> bool:
        """Integrate Zed MCP configuration (settings.json, context_servers key)."""
        if self.in_repo:
            zed_path = self.project_root / ".zed" / "settings.json"
            success = self._integrate_json_config(zed_path, "zed", force)
            if success:
                self.integrated_paths.append(zed_path)
                self._log(f"  ✅ Integrated in-repo Zed MCP: {zed_path}")
            # Zed Agent reads a project-root AGENTS.md as project instructions
            agents_md = self.project_root / "AGENTS.md"
            self._write_rule_file(agents_md, self.generate_rules_content("zed"), force)
            self.integrated_paths.append(agents_md)
            return success

        zed_path = self._get_zed_global_config_path()
        success = self._integrate_json_config(zed_path, "zed", force)
        if success:
            self.integrated_paths.append(zed_path)
            self._log(f"  ✅ Integrated global Zed MCP (Ghost Mode): {zed_path}")
        # Zed Agent loads this file as personal (global) instructions
        zed_rules = self._get_zed_global_rules_path()
        try:
            self._write_rule_file(zed_rules, self.generate_rules_content("zed"), force)
            self.integrated_paths.append(zed_rules)
            self._log(f"  ✅ Integrated global Zed rules (Ghost Mode): {zed_rules}")
        except OSError as exc:
            self._notice(
                f"Zed: could not write personal instructions ({exc}). "
                "Run `learnloop init --ide zed --in-repo` to add AGENTS.md to this project instead."
            )
        return success

    RULES_HEADING = "## LearnLoop (learning companion)"
    # Heading, intro lines, then the contiguous numbered rule list: exactly the block we generate.
    _RULES_BLOCK_RE = re.compile(
        r"^## LearnLoop \(learning companion\)[ \t]*\r?\n(?:(?!\d+\. ).*\r?\n)*?(?:\d+\. .*(?:\r?\n|\Z))+",
        re.MULTILINE,
    )

    @classmethod
    def refresh_rules_text(cls, current: str, new_rules: str) -> Optional[str]:
        """Return `current` with LearnLoop's own rules block swapped for `new_rules`.

        Only the generated block (heading + intro + numbered list) is replaced; anything the user
        wrote around it is preserved. Returns None when no LearnLoop block is recognisable.
        """
        m = cls._RULES_BLOCK_RE.search(current)
        if not m:
            return None
        eol = "\r\n" if "\r\n" in current else "\n"
        replacement = new_rules.strip().replace("\n", eol)
        if m.group(0).endswith("\n"):
            replacement += eol
        return current[: m.start()] + replacement + current[m.end():]

    def rules_status(self, ide: str) -> str:
        """'missing' | 'outdated' | 'current' for the first rules file mentioning LearnLoop."""
        path = self.rules_installed(ide)
        if path is None:
            return "missing"
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return "missing"
        refreshed = self.refresh_rules_text(text, self.CANONICAL_RULES)
        if refreshed is None or refreshed == text:
            return "current"
        return "outdated"

    def _write_rule_file(self, path: Path, content: str, force: bool) -> bool:
        if path.exists() and not force:
            try:
                current = path.read_text(encoding="utf-8")
                if "LearnLoop" in current:
                    refreshed = self.refresh_rules_text(current, content)
                    if refreshed is not None and refreshed != current:
                        path.write_text(refreshed, encoding="utf-8")
                        self._log(f"  ✅ Updated LearnLoop rules to the current version: {path}")
                        self._notice(f"Updated LearnLoop agent rules in {path}")
                        return True
                    self._log(f"  ⚠️  LearnLoop already integrated: {path}")
                    return True
                path.write_text(current + "\n\n" + content, encoding="utf-8")
            except Exception:
                path.write_text(content, encoding="utf-8")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        self._log(f"  ✅ Integrated rules: {path}")
        return True
    
    def _integrate_json_config(self, config_path: Path, ide: str, force: bool) -> bool:
        """Integrate with JSON-based config (VS Code, Zed, Claude, Cursor, Antigravity)."""
        config = {}
        if config_path.exists() and not force:
            try:
                config = json.loads(config_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._log(f"  ⚠️  Config file corrupt, overwriting: {config_path}")
        
        mcp_config = self.get_mcp_config(ide)
        root_key = list(mcp_config.keys())[0]
        
        if root_key not in config or not isinstance(config[root_key], dict):
            config[root_key] = {}
        
        config[root_key].update(mcp_config[root_key])
        
        # Dual MCP: Co-register CodeGraph if available
        cg_config = self.get_codegraph_mcp_config(ide)
        if cg_config:
            cg_root_key = list(cg_config.keys())[0]
            if cg_root_key not in config or not isinstance(config[cg_root_key], dict):
                config[cg_root_key] = {}
            if "codegraph" in config[cg_root_key]:
                # Never overwrite a user's own CodeGraph entry, and never claim ownership of it.
                self._log(f"  ℹ️  CodeGraph MCP already configured, leaving as is: {config_path}")
            else:
                config[cg_root_key].update(cg_config[cg_root_key])
                self._record_codegraph_registration(config_path)
                self._log(f"  ✅ CodeGraph MCP co-registered: {config_path}")
        else:
            self._log("  ℹ️  CodeGraph not installed — skipping co-registration")
        
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
        return True
    
    def _integrate_generic_rules(self, config_path: Path, force: bool) -> bool:
        """Integrate with generic rules file."""
        return self._write_rule_file(config_path, self.generate_rules_content("generic"), force)

    @staticmethod
    def _codegraph_manifest_path() -> Path:
        """Manifest of config files where LearnLoop itself added the 'codegraph' MCP entry."""
        return Path.home() / ".learnloop" / "codegraph_registered.json"

    @staticmethod
    def _manifest_key(config_path: Path) -> str:
        return os.path.normcase(str(config_path))

    @classmethod
    def _read_codegraph_manifest(cls) -> List[str]:
        try:
            data = json.loads(cls._codegraph_manifest_path().read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) for x in data]
        except (OSError, ValueError):
            pass
        return []

    @classmethod
    def _write_codegraph_manifest(cls, entries: List[str]) -> None:
        path = cls._codegraph_manifest_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(sorted(set(entries)), indent=2), encoding="utf-8")
        except OSError:
            pass

    @classmethod
    def _record_codegraph_registration(cls, config_path: Path) -> None:
        cls._write_codegraph_manifest(cls._read_codegraph_manifest() + [cls._manifest_key(config_path)])

    @classmethod
    def _owns_codegraph_entry(cls, config_path: Path) -> bool:
        return cls._manifest_key(config_path) in cls._read_codegraph_manifest()

    @classmethod
    def _release_codegraph_registration(cls, config_path: Path) -> None:
        key = cls._manifest_key(config_path)
        cls._write_codegraph_manifest([e for e in cls._read_codegraph_manifest() if e != key])

    @staticmethod
    def _uninstall_from_json(config_path: Path) -> bool:
        """Remove the 'learnloop' server entry (and 'codegraph' only if LearnLoop added it) from a JSON config file."""
        try:
            if not config_path.exists():
                return False
        except (OSError, PermissionError):
            return False
        try:
            content = config_path.read_text(encoding="utf-8")
            data = json.loads(content)
            modified = False
            owns_codegraph = LearnLoopIntegrator._owns_codegraph_entry(config_path)
            removed_codegraph = False

            for key in ("mcpServers", "servers", "context_servers"):
                if key in data and isinstance(data[key], dict):
                    if "learnloop" in data[key]:
                        del data[key]["learnloop"]
                        modified = True
                    if owns_codegraph and "codegraph" in data[key]:
                        del data[key]["codegraph"]
                        modified = True
                        removed_codegraph = True

            if owns_codegraph and removed_codegraph:
                LearnLoopIntegrator._release_codegraph_registration(config_path)

            if modified:
                config_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                return True
        except Exception:
            pass
        return False

    @staticmethod
    def _strip_rule_file(path: Path) -> bool:
        """Remove LearnLoop rules from a rule file, or delete it if it only contained LearnLoop rules."""
        try:
            if not path.exists():
                return False
        except (OSError, PermissionError):
            return False
        try:
            content = path.read_text(encoding="utf-8")
            if "## LearnLoop (learning companion)" not in content and "# learnloop" not in content.lower():
                return False

            if ".learnloop" in str(path):
                path.unlink(missing_ok=True)
                return True

            lines = content.splitlines()
            filtered = []
            skip = False
            for line in lines:
                if line.strip().startswith("## LearnLoop (learning companion)"):
                    skip = True
                    continue
                if skip and line.startswith("## ") and not line.strip().startswith("## LearnLoop"):
                    skip = False
                if not skip:
                    filtered.append(line)

            remaining = "\n".join(filtered).strip()
            if not remaining:
                path.unlink(missing_ok=True)
            else:
                path.write_text(remaining + "\n", encoding="utf-8")
            return True
        except Exception:
            return False

    def _uninstall_cursor_hooks(self) -> List[Path]:
        """Remove LearnLoop briefing hook from Cursor hooks.json without touching other user hooks."""
        cleaned = []
        paths = [
            self.project_root / ".cursor" / "hooks.json",
            self._get_cursor_global_hooks_path(),
        ]
        cmd_target = "learnloop briefing --brief"
        for p in paths:
            try:
                if not p.exists():
                    continue
                data = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or "hooks" not in data or not isinstance(data["hooks"], dict):
                    continue
                hooks = data["hooks"]
                session_start = hooks.get("sessionStart")
                if isinstance(session_start, list):
                    filtered = [
                        h for h in session_start
                        if not (isinstance(h, dict) and "briefing --brief" in str(h.get("command", "")))
                    ]
                    if len(filtered) != len(session_start):
                        if filtered:
                            hooks["sessionStart"] = filtered
                        else:
                            del hooks["sessionStart"]

                        other_keys = [k for k in data.keys() if k not in ("version", "hooks")]
                        if not hooks and not other_keys:
                            p.unlink(missing_ok=True)
                            if p.parent.exists() and not any(p.parent.iterdir()):
                                try:
                                    p.parent.rmdir()
                                except Exception:
                                    pass
                        else:
                            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
                        cleaned.append(p)
            except Exception:
                pass
        return cleaned

    def _uninstall_claude_hooks(self) -> List[Path]:
        """Remove LearnLoop briefing hook from Claude settings.json without touching other user settings."""
        cleaned = []
        paths = [
            self.project_root / ".claude" / "settings.json",
            self._get_claude_global_settings_path(),
        ]
        cmd_target = "learnloop briefing --brief"
        for p in paths:
            try:
                if not p.exists():
                    continue
                data = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or "hooks" not in data or not isinstance(data["hooks"], dict):
                    continue
                hooks = data["hooks"]
                session_start = hooks.get("SessionStart")
                if isinstance(session_start, list):
                    filtered = []
                    modified = False
                    for entry in session_start:
                        if isinstance(entry, dict) and entry.get("matcher") == "startup|resume":
                            subhooks = entry.get("hooks", [])
                            if isinstance(subhooks, list):
                                rem = [
                                    sh for sh in subhooks
                                    if not (isinstance(sh, dict) and "briefing --brief" in str(sh.get("command", "")))
                                ]
                                if len(rem) != len(subhooks):
                                    modified = True
                                    if rem:
                                        filtered.append({**entry, "hooks": rem})
                                    continue
                        filtered.append(entry)

                    if modified:
                        if filtered:
                            hooks["SessionStart"] = filtered
                        else:
                            del hooks["SessionStart"]

                        other_keys = [k for k in data.keys() if k != "hooks"]
                        if not hooks and not other_keys:
                            p.unlink(missing_ok=True)
                            if p.parent.exists() and not any(p.parent.iterdir()):
                                try:
                                    p.parent.rmdir()
                                except Exception:
                                    pass
                        else:
                            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
                        cleaned.append(p)
            except Exception:
                pass
        return cleaned

    def uninstall_ide(self, ide: str) -> List[Path]:
        """Safely remove LearnLoop MCP configuration and rules for a specific IDE."""
        cleaned_paths = []
        if ide == "vscode":
            if self.in_repo:
                for p in (self.project_root / ".vscode" / "mcp.json", self.project_root / ".vscode" / "settings.json"):
                    if self._uninstall_from_json(p):
                        cleaned_paths.append(p)
                in_repo_copilot = self.project_root / ".github" / "copilot-instructions.md"
                if self._strip_rule_file(in_repo_copilot):
                    cleaned_paths.append(in_repo_copilot)
                in_repo_inst = self.project_root / ".github" / "instructions" / "learnloop.instructions.md"
                if in_repo_inst.exists():
                    try:
                        in_repo_inst.unlink()
                        cleaned_paths.append(in_repo_inst)
                    except Exception:
                        pass
            for p in self._get_vscode_user_mcp_paths():
                if self._uninstall_from_json(p):
                    cleaned_paths.append(p)
            for p in self._get_vscode_user_settings_paths():
                mcp_cleaned = self._uninstall_from_json(p)
                locs_cleaned = self._uninstall_vscode_copilot_locations(p)
                if mcp_cleaned or locs_cleaned:
                    cleaned_paths.append(p)
            for p in self._get_vscode_cline_mcp_paths():
                if self._uninstall_from_json(p):
                    cleaned_paths.append(p)

            copilot_inst = self._get_vscode_copilot_instructions_path()
            if copilot_inst.exists():
                try:
                    copilot_inst.unlink()
                    cleaned_paths.append(copilot_inst)
                    if copilot_inst.parent.exists() and not any(copilot_inst.parent.iterdir()):
                        copilot_inst.parent.rmdir()
                except Exception:
                    pass

        elif ide == "cursor":
            if self.in_repo:
                p_mcp = self.project_root / ".cursor" / "mcp.json"
                if self._uninstall_from_json(p_mcp):
                    cleaned_paths.append(p_mcp)
                p_rules = self.project_root / ".cursorrules"
                if self._strip_rule_file(p_rules):
                    cleaned_paths.append(p_rules)
            p_global = self._get_cursor_global_config_path()
            if self._uninstall_from_json(p_global):
                cleaned_paths.append(p_global)
            p_cursor_rules = self._get_cursor_global_rules_path()
            if p_cursor_rules.exists():
                try:
                    p_cursor_rules.unlink()
                    cleaned_paths.append(p_cursor_rules)
                except Exception:
                    pass
            p_cursor_home = Path.home() / ".cursorrules"
            if self._strip_rule_file(p_cursor_home):
                cleaned_paths.append(p_cursor_home)
            cleaned_paths.extend(self._uninstall_cursor_hooks())

        elif ide == "windsurf":
            if self.in_repo:
                p_mcp = self.project_root / ".windsurf" / "mcp_config.json"
                if self._uninstall_from_json(p_mcp):
                    cleaned_paths.append(p_mcp)
                p_rules = self.project_root / ".windsurfrules"
                if self._strip_rule_file(p_rules):
                    cleaned_paths.append(p_rules)
            p_global = self._get_windsurf_global_config_path()
            if self._uninstall_from_json(p_global):
                cleaned_paths.append(p_global)
            p_ws_rules = self._get_windsurf_global_rules_path()
            if self._strip_rule_file(p_ws_rules):
                cleaned_paths.append(p_ws_rules)

        elif ide == "claude":
            if self.in_repo:
                p_rules = self.project_root / "CLAUDE.md"
                if self._strip_rule_file(p_rules):
                    cleaned_paths.append(p_rules)
            p_claude_desktop = self._get_claude_desktop_config_path()
            if p_claude_desktop and self._uninstall_from_json(p_claude_desktop):
                cleaned_paths.append(p_claude_desktop)
            p_claude_rules = self._get_claude_global_rules_path()
            if self._strip_rule_file(p_claude_rules):
                cleaned_paths.append(p_claude_rules)
            cleaned_paths.extend(self._uninstall_claude_hooks())

        elif ide == "zed":
            if self.in_repo:
                p_zed = self.project_root / ".zed" / "settings.json"
                if self._uninstall_from_json(p_zed):
                    cleaned_paths.append(p_zed)
            if self.in_repo:
                p_zed_rules = self.project_root / "AGENTS.md"
                if self._strip_rule_file(p_zed_rules):
                    cleaned_paths.append(p_zed_rules)
            p_global = self._get_zed_global_config_path()
            if self._uninstall_from_json(p_global):
                cleaned_paths.append(p_global)
            p_zed_global_rules = self._get_zed_global_rules_path()
            if self._strip_rule_file(p_zed_global_rules):
                cleaned_paths.append(p_zed_global_rules)

        elif ide == "agents":
            if self.in_repo:
                for fn in ("AGENTS.md", "GEMINI.md"):
                    p = self.project_root / fn
                    if self._strip_rule_file(p):
                        cleaned_paths.append(p)
            ag_mcp = self._get_antigravity_global_config_path()
            if self._uninstall_from_json(ag_mcp):
                cleaned_paths.append(ag_mcp)
            for p_global in self._get_agents_global_rule_paths():
                if self._strip_rule_file(p_global):
                    cleaned_paths.append(p_global)

        elif ide == "any":
            for p in self.ide_configs.get("any", []):
                if self._strip_rule_file(p):
                    cleaned_paths.append(p)

        return cleaned_paths

    def uninstall_all(self) -> List[Path]:
        """Safely remove LearnLoop MCP configs and rules across all supported IDEs."""
        cleaned = []
        for ide in ("vscode", "cursor", "windsurf", "claude", "zed", "agents", "any"):
            cleaned.extend(self.uninstall_ide(ide))
        seen = set()
        deduped = []
        for p in cleaned:
            if p not in seen:
                seen.add(p)
                deduped.append(p)
        return deduped

    def run(self, args, quiet: bool = False):
        """Run integration based on command line args."""
        self.quiet = quiet
        parser = argparse.ArgumentParser(description="LearnLoop Universal Integration")
        parser.add_argument(
            "--ide",
            choices=["auto", "vscode", "cursor", "claude", "windsurf", "zed", "agents", "all"],
            default="auto",
            help="IDE to integrate with",
        )
        parser.add_argument("--force", action="store_true", help="Force overwrite existing configs")
        parser.add_argument("--all", action="store_true", help="Configure all supported IDEs")
        parser.add_argument(
            "--in-repo", action="store_true", help="Store configs in-repo rather than global user configs"
        )

        parsed_args = parser.parse_args(args)
        if parsed_args.in_repo:
            self.in_repo = True
            self._refresh_ide_configs()

        if not self.quiet:
            print("🔧 LearnLoop Universal Integration")
            print("=" * 40)

        # Setup everything if --all specified
        if parsed_args.all:
            parsed_args.ide = "all"

        # Detect IDEs
        if parsed_args.ide == "auto":
            detected_ides = self.detect_ide()
            if not detected_ides:
                self._log("couldn't detect IDE; pass --ide")
                return {
                    "success": False,
                    "detected_ides": [],
                    "integrated_paths": [],
                    "error": "couldn't detect IDE; pass --ide",
                }
            if not self.quiet:
                ide_label = "IDE" if len(detected_ides) == 1 else "IDEs"
                print(f"📋 Detected {ide_label}: {', '.join(detected_ides)}")
            ides_to_integrate = detected_ides
        elif parsed_args.ide == "all":
            ides_to_integrate = [k for k in self.ide_configs.keys() if k != "any"]
        else:
            ides_to_integrate = [parsed_args.ide]

        # Integrate with IDEs
        for ide in ides_to_integrate:
            if ide != "any":  # Skip "any" in IDE integration
                self.integrate_ide(ide, parsed_args.force)

        if not self.quiet:
            print("\n✅ Integration Complete!")
            print("\n📋 Next Steps:")
            print("1. Restart your IDE for MCP config to take effect")
            print("2. Work with AI as usual - LearnLoop will track automatically")

        return {
            "success": True,
            "detected_ides": ides_to_integrate,
            "integrated_paths": list(dict.fromkeys(self.integrated_paths)),
            "notices": list(self.notices),
        }

def main():
    """Main entry point."""
    integrator = LearnLoopIntegrator()
    integrator.run(sys.argv[1:])

if __name__ == "__main__":
    main()
