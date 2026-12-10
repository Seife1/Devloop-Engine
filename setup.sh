#!/usr/bin/env bash
# LearnLoop One-Shot Universal Installer for macOS and Linux
# Usage: curl -fsSL https://learnloop.dev/setup.sh | bash
# Or run locally: ./setup.sh

set -euo pipefail

# Detect OS and Architecture
OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
ARCH="$(uname -m)"

echo ""
echo -e "\033[1;36m  ◈ LEARNLOOP ◉ GHOST MODE ◈ 100% LOCAL-FIRST\033[0m"
echo -e "\033[90m    AI Learning Companion • Zero Telemetry • Local SQLite\033[0m"
echo -e "\033[90m    System: $OS ($ARCH)\033[0m"
echo ""

# Detect installed editors/IDEs
DETECTED_EDITORS=()
if [ -d "$HOME/.cursor" ] || [ -d "$HOME/Library/Application Support/Cursor" ] || [ -d "$HOME/.config/Cursor" ]; then
  DETECTED_EDITORS+=("Cursor")
fi
if [ -d "$HOME/.vscode" ] || [ -d "$HOME/Library/Application Support/Code" ] || [ -d "$HOME/.config/Code" ]; then
  DETECTED_EDITORS+=("VS Code")
fi
if [ -d "$HOME/.windsurf" ] || [ -d "$HOME/Library/Application Support/Windsurf" ] || [ -d "$HOME/.config/Windsurf" ]; then
  DETECTED_EDITORS+=("Windsurf")
fi
if [ -d "$HOME/Library/Application Support/Claude" ] || [ -d "$HOME/.config/Claude" ]; then
  DETECTED_EDITORS+=("Claude Desktop")
fi
if [ -d "$HOME/.config/zed" ] || [ -d "$HOME/Library/Application Support/Zed" ]; then
  DETECTED_EDITORS+=("Zed")
fi

if [ ${#DETECTED_EDITORS[@]} -gt 0 ]; then
  EDITORS_STR=$(IFS=', '; echo "${DETECTED_EDITORS[*]}")
  echo -e "\033[1;33m  ⚡ Detected Editors: $EDITORS_STR (ready for zero-config MCP)\033[0m"
  echo ""
fi

DOWNLOAD_BINARY=true
ASSET_NAME=""

case "$OS" in
  darwin)
    if [ "$ARCH" = "arm64" ]; then
      ASSET_NAME="learnloop-darwin-arm64"
    else
      ASSET_NAME="learnloop-darwin-x64"
    fi
    ;;
  linux)
    if [ "$ARCH" = "x86_64" ] || [ "$ARCH" = "amd64" ]; then
      ASSET_NAME="learnloop-linux-x64"
    else
      DOWNLOAD_BINARY=false
    fi
    ;;
  *)
    echo "Unsupported OS: $OS"
    exit 1
    ;;
esac

# Download a release binary to a temp file, verify its SHA-256 against the release's checksums.txt,
# and only then move it into place. On any problem, set FALLBACK_REASON and return 1 so the caller
# can say why it is installing from source instead.
FALLBACK_REASON=""
download_verified_binary() {
  local asset="$1" dest="$2"
  local base="${LEARNLOOP_RELEASE_BASE:-https://github.com/Seife1/Devloop-Engine/releases/latest/download}"
  local tmp
  tmp="$(mktemp -d 2>/dev/null)" || { FALLBACK_REASON="could not create a temporary directory"; return 1; }

  if ! curl -fsSL "$base/$asset" -o "$tmp/$asset" 2>/dev/null; then
    FALLBACK_REASON="no prebuilt binary is published for this release ($asset)"
    rm -rf "$tmp"; return 1
  fi
  if ! curl -fsSL "$base/checksums.txt" -o "$tmp/checksums.txt" 2>/dev/null; then
    FALLBACK_REASON="the release has no checksums.txt, so the download cannot be verified"
    rm -rf "$tmp"; return 1
  fi

  local expected actual
  expected="$(awk -v a="$asset" '$2 == a || $2 == "*" a { print $1; exit }' "$tmp/checksums.txt")"
  if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$tmp/$asset" | awk '{print $1}')"
  elif command -v shasum >/dev/null 2>&1; then
    actual="$(shasum -a 256 "$tmp/$asset" | awk '{print $1}')"
  else
    FALLBACK_REASON="no sha256sum/shasum tool available to verify the download"
    rm -rf "$tmp"; return 1
  fi
  if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then
    FALLBACK_REASON="checksum mismatch for $asset (refusing to install an unverified binary)"
    rm -rf "$tmp"; return 1
  fi

  mv "$tmp/$asset" "$dest" && rm -rf "$tmp"
}

BIN_DIR="$HOME/.learnloop/bin"
mkdir -p "$BIN_DIR"
EXE_PATH="$BIN_DIR/learnloop"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || echo "")"
LOCAL_DIST="$SCRIPT_DIR/dist/learnloop"

INSTALL_SUCCESS=false

if [ -f "$LOCAL_DIST" ]; then
  echo -e "\033[36m[1/3] Using locally built binary from dist...\033[0m"
  cp "$LOCAL_DIST" "$EXE_PATH"
  INSTALL_SUCCESS=true
elif [ "$DOWNLOAD_BINARY" = true ]; then
  echo -e "\033[36m[1/3] Standalone binary & environment check ($OS $ARCH)...\033[0m"
  if download_verified_binary "$ASSET_NAME" "$EXE_PATH"; then
    echo -e "\033[32m      [OK] Downloaded and verified $ASSET_NAME (SHA-256)\033[0m"
    INSTALL_SUCCESS=true
  fi
elif [ "$DOWNLOAD_BINARY" = false ]; then
  FALLBACK_REASON="no prebuilt binary for $OS/$ARCH"
fi

if [ "$INSTALL_SUCCESS" = false ]; then
  echo -e "\033[36m[1/3] Setting up environment...\033[0m"
  if [ -n "$FALLBACK_REASON" ]; then
    echo -e "\033[33m      Installing from source instead: $FALLBACK_REASON.\033[0m"
    echo -e "\033[90m      This needs git and internet access and takes about a minute.\033[0m"
  fi
  if ! command -v git >/dev/null 2>&1; then
    echo -e "\033[31m  Error: git is required to install LearnLoop from source, and was not found.\033[0m"
    echo -e "\033[31m  Install git (https://git-scm.com/downloads) and run this installer again.\033[0m"
    exit 1
  fi
  if ! command -v uv >/dev/null 2>&1; then
    echo -e "      * Bootstrapping standalone package engine (uv)..."
    curl -LsSf https://astral.sh/uv/install.sh 2>/dev/null | env CARGO_DIST_FORCE_INSTALL=true sh >/dev/null 2>&1 || true
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  fi

  UV_BIN="$(command -v uv 2>/dev/null || echo "$HOME/.local/bin/uv")"
  if [ -x "$UV_BIN" ]; then
    echo -e "\033[36m[2/3] Installing LearnLoop engine (fetching packages, ~15s)...\033[0m"
    if "$UV_BIN" tool install "git+https://github.com/Seife1/Devloop-Engine.git" --force --quiet 2>/dev/null; then
      INSTALL_SUCCESS=true
      echo -e "\033[32m      [OK] LearnLoop installed successfully\033[0m"
    fi
  fi

  if [ "$INSTALL_SUCCESS" = false ]; then
    echo -e "\033[36m[2/3] Installing LearnLoop via package fallback...\033[0m"
    if command -v pipx >/dev/null 2>&1; then
      pipx install "git+https://github.com/Seife1/Devloop-Engine.git" --quiet 2>/dev/null && INSTALL_SUCCESS=true
    elif command -v pip3 >/dev/null 2>&1; then
      (pip3 install --user "git+https://github.com/Seife1/Devloop-Engine.git" --quiet 2>/dev/null || pip3 install --user --break-system-packages "git+https://github.com/Seife1/Devloop-Engine.git" --quiet 2>/dev/null) && INSTALL_SUCCESS=true
    elif python3 -m pip --version >/dev/null 2>&1; then
      (python3 -m pip install --user "git+https://github.com/Seife1/Devloop-Engine.git" --quiet 2>/dev/null || python3 -m pip install --user --break-system-packages "git+https://github.com/Seife1/Devloop-Engine.git" --quiet 2>/dev/null) && INSTALL_SUCCESS=true
    fi
  fi

  if [ "$INSTALL_SUCCESS" = false ]; then
    echo -e "\033[31m  Error: Installation failed. Please ensure git and internet access are available.\033[0m"
    exit 1
  fi

  # Resolve target binary
  RESOLVED_BIN="$(command -v learnloop 2>/dev/null || true)"
  if [ -z "$RESOLVED_BIN" ]; then
    for candidate in "$HOME/.local/bin/learnloop" "$HOME/Library/Python/3.*/bin/learnloop"; do
      for c in $candidate; do
        if [ -f "$c" ]; then
          RESOLVED_BIN="$c"
          break 2
        fi
      done
    done
  fi

  if [ -n "$RESOLVED_BIN" ] && [ -f "$RESOLVED_BIN" ]; then
    cp "$RESOLVED_BIN" "$EXE_PATH"
  fi
fi

chmod +x "$EXE_PATH"

if [ "$OS" = "darwin" ]; then
  xattr -d com.apple.quarantine "$EXE_PATH" 2>/dev/null || true
  codesign -s - "$EXE_PATH" 2>/dev/null || true
fi

# Add to PATH in all relevant shell profiles
PROFILE_UPDATED=false
for profile in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
  if [ -f "$profile" ]; then
    PROFILE_UPDATED=true
    if ! grep -q "$BIN_DIR" "$profile" 2>/dev/null; then
      echo "export PATH=\"\$PATH:$BIN_DIR\"" >> "$profile"
    fi
  fi
done

if [ "$PROFILE_UPDATED" = false ]; then
  echo "export PATH=\"\$PATH:$BIN_DIR\"" >> "$HOME/.profile"
fi

# CodeGraph AST Intelligence Engine (optional companion)
echo ""
echo -e "\033[90m  ----------------------------------------------------------------\033[0m"
echo -e "\033[1;36m   OPTIONAL: CodeGraph code intelligence (github.com/colbymchenry/codegraph)\033[0m"
echo -e "\033[90m   Pre-indexes your repo so AI agents use fewer tokens finding code\033[0m"
echo -e "\033[90m  ----------------------------------------------------------------\033[0m"
CG_INSTALLED=false
if command -v codegraph >/dev/null 2>&1; then
  echo -e "\033[32m  [OK] CodeGraph CLI already installed.\033[0m"
  CG_INSTALLED=true
else
  INSTALL_CG="n"
  # Ask only when a person can answer (works for `curl | sh` too); never block non-interactive runs.
  if [ -r /dev/tty ]; then
    echo -e "\033[90m   This runs the upstream installer from the CodeGraph repo's main branch.\033[0m"
    echo -e "\033[90m   Note: CodeGraph is a separate tool and reports anonymous usage stats unless you run: codegraph telemetry off\033[0m"
    printf "  Install CodeGraph? (y/N): "
    read -r INSTALL_CG < /dev/tty || INSTALL_CG="n"
  fi
  if [ "$INSTALL_CG" = "y" ] || [ "$INSTALL_CG" = "Y" ]; then
    echo -e "\033[36m  Installing CodeGraph standalone binary...\033[0m"
    if curl -fsSL https://raw.githubusercontent.com/colbymchenry/codegraph/main/install.sh | sh; then
      export PATH="$HOME/.codegraph/bin:$PATH"
      if command -v codegraph >/dev/null 2>&1; then
        echo -e "\033[32m  [OK] CodeGraph installed. In each project, run: codegraph init\033[0m"
        CG_INSTALLED=true
      else
        echo -e "\033[33m  [SKIP] CodeGraph installer finished but 'codegraph' was not found on PATH.\033[0m"
      fi
    else
      echo -e "\033[33m  [SKIP] CodeGraph installation failed (see output above). LearnLoop is unaffected.\033[0m"
    fi
  else
    echo -e "\033[90m  [SKIP] CodeGraph not installed. Install later: npm i -g @colbymchenry/codegraph\033[0m"
  fi
fi

echo -e "\033[36m[3/3] Verifying installation & local database...\033[0m"
DOCTOR_OUT="$("$EXE_PATH" doctor 2>&1)" || true
if echo "$DOCTOR_OUT" | grep -q "ok"; then
  echo -e "\033[32m      [OK] Doctor check passed (local SQLite engine ready)\033[0m"
else
  echo "$DOCTOR_OUT"
fi

echo ""
echo -e "\033[32m  +-------------------------------------------------------------+\033[0m"
echo -e "\033[32m  |                 INSTALLATION COMPLETE                       |\033[0m"
echo -e "\033[32m  +-------------------------------------------------------------+\033[0m"
echo -e "\033[1;37m  * Executable:      $EXE_PATH\033[0m"
echo -e "\033[1;37m  * User PATH:       ~/.learnloop/bin permanently added\033[0m"
echo -e "\033[1;37m  * Architecture:    100% Local SQLite - Zero telemetry sent\033[0m"
if [ "$CG_INSTALLED" = true ]; then
  echo -e "\033[36m  * CodeGraph:       Installed - run `codegraph init` in each project to index it\033[0m"
else
  echo -e "\033[90m  * CodeGraph:       Not installed (optional)\033[0m"
fi
if [ ${#DETECTED_EDITORS[@]} -gt 0 ]; then
  echo -e "\033[36m  * Detected IDEs:   $EDITORS_STR (MCP ready)\033[0m"
fi
echo ""
echo -e "\033[1;33m  QUICK START FOR NEW USERS:\033[0m"
echo ""
echo -e "\033[36m  1. Verify engine & database:\033[0m"
echo -e "\033[1;37m     learnloop doctor\033[0m"
echo ""
echo -e "\033[36m  2. Connect to any project (Ghost Mode - 0 repo pollution):\033[0m"
echo -e "\033[1;37m     cd /path/to/your/project\033[0m"
echo -e "\033[33m     learnloop init\033[0m"
echo ""
echo -e "\033[36m  3. Open local learning dashboard:\033[0m"
echo -e "\033[1;37m     learnloop dashboard   (or: learnloop gui)\033[0m"
echo ""
echo -e "\033[90m  * In active projects: run 'learnloop briefing' or '/review' in IDE chat\033[0m"
echo -e "\033[90m  * Full command list:  learnloop --help\033[0m"
echo -e "\033[90m  * Clean uninstaller:  learnloop uninstall\033[0m"
echo -e "\033[32m  +-------------------------------------------------------------+\033[0m"
echo ""
