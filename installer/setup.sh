#!/usr/bin/env bash
set -uo pipefail

SKIP_SHORTCUTS=0
SKIP_LAUNCH=0
SKIP_LOGIN=0
NON_INTERACTIVE=0

for arg in "$@"; do
    case "$arg" in
        --skip-shortcuts) SKIP_SHORTCUTS=1 ;;
        --skip-launch) SKIP_LAUNCH=1 ;;
        --skip-login) SKIP_LOGIN=1 ;;
        --non-interactive) NON_INTERACTIVE=1 ;;
    esac
done

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
ROOT_DIR="$(cd -P "${SCRIPT_DIR}/.." >/dev/null 2>&1 && pwd)"
BACKEND_DIR="${ROOT_DIR}/backend"
DATA_DIR="${BACKEND_DIR}/data"
VENV_DIR="${BACKEND_DIR}/.venv"
VENV_PYTHON="${VENV_DIR}/bin/python"
REQUIREMENTS_FILE="${BACKEND_DIR}/requirements.txt"
ENV_EXAMPLE_FILE="${BACKEND_DIR}/.env.example"
ENV_FILE="${BACKEND_DIR}/.env"

mkdir -p "$DATA_DIR"
LOG_FILE="${DATA_DIR}/setup.log"

log_msg() {
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >>"$LOG_FILE" 2>/dev/null || true
}

step_msg() {
    printf '\n[%s] %s\n' "$1" "$2"
    log_msg "STEP [$1] $2"
}

ok_msg() {
    printf '  OK: %s\n' "$1"
    log_msg "OK: $1"
}

info_msg() {
    printf '  %s\n' "$1"
    log_msg "INFO: $1"
}

warn_msg() {
    printf '  Note: %s\n' "$1"
    log_msg "WARN: $1"
}

die_msg() {
    printf '\nSetup could not finish: %s\n' "$1" >&2
    if [ -n "${2:-}" ]; then
        printf '\n%b\n' "$2" >&2
    fi
    printf '\nSetup log saved at: %s\n' "$LOG_FILE" >&2
    log_msg "ERROR: $1 | ${2:-}"
    exit 1
}

# Include common user CLI and Homebrew locations on PATH
for extra in "$HOME/.local/bin" "$HOME/.antigravity/bin" "$HOME/.opencode/bin" "$HOME/.cargo/bin" "/opt/homebrew/bin" "/opt/homebrew/sbin" "/usr/local/bin"; do
    if [ -d "$extra" ] && [[ ":$PATH:" != *":$extra:"* ]]; then
        PATH="${extra}:${PATH}"
    fi
done
export PATH

IS_MACOS=0
OS_LABEL="Linux"
if [ "$(uname -s)" = "Darwin" ]; then
    IS_MACOS=1
    OS_LABEL="macOS"
fi

check_python_candidate() {
    local py="$1"
    [ -n "$py" ] && [ -x "$py" ] || return 1
    "$py" -c 'import sys; assert (3, 11) <= sys.version_info[:2] <= (3, 14)' >/dev/null 2>&1
}

find_python() {
    local cand path
    for cand in python3.12 python3.11 python3.13 python3; do
        path="$(command -v "$cand" 2>/dev/null || true)"
        if check_python_candidate "$path"; then
            echo "$path"
            return 0
        fi
    done
    return 1
}

detect_pkg_hint() {
    local pkg_deb="$1" pkg_arch="$2" pkg_fed="$3" pkg_brew="${4:-$3}"
    if [ "$IS_MACOS" -eq 1 ]; then
        if command -v brew >/dev/null 2>&1; then
            echo "brew install ${pkg_brew}"
        else
            echo "Install Homebrew (https://brew.sh), then run: brew install ${pkg_brew}"
        fi
        return 0
    fi
    if command -v apt-get >/dev/null 2>&1; then
        echo "sudo apt update && sudo apt install -y ${pkg_deb}"
    elif command -v pacman >/dev/null 2>&1; then
        echo "sudo pacman -S ${pkg_arch}"
    elif command -v dnf >/dev/null 2>&1; then
        echo "sudo dnf install -y ${pkg_fed}"
    elif command -v zypper >/dev/null 2>&1; then
        echo "sudo zypper install -y ${pkg_fed}"
    else
        echo "Install ${pkg_deb} / ${pkg_arch} using your distribution package manager."
    fi
}

find_luajit() {
    if [ "$IS_MACOS" -eq 1 ]; then
        for lib in \
            /opt/homebrew/lib/libluajit-5.1.dylib \
            /usr/local/lib/libluajit-5.1.dylib; do
            [ -f "$lib" ] && return 0
        done
        if command -v brew >/dev/null 2>&1; then
            local prefix
            prefix="$(brew --prefix luajit 2>/dev/null || true)"
            [ -n "$prefix" ] && [ -f "${prefix}/lib/libluajit-5.1.dylib" ] && return 0
        fi
        return 1
    fi
    if command -v ldconfig >/dev/null 2>&1 && ldconfig -p 2>/dev/null | grep -q "libluajit-5.1"; then
        return 0
    fi
    for lib in \
        /usr/lib/x86_64-linux-gnu/libluajit-5.1.so.2 \
        /usr/lib/x86_64-linux-gnu/libluajit-5.1.so \
        /usr/lib/aarch64-linux-gnu/libluajit-5.1.so.2 \
        /usr/lib64/libluajit-5.1.so.2 \
        /usr/lib64/libluajit-5.1.so \
        /usr/lib/libluajit-5.1.so.2 \
        /usr/lib/libluajit-5.1.so \
        /usr/local/lib/libluajit-5.1.so.2; do
        [ -f "$lib" ] && return 0
    done
    return 1
}

configured_provider() {
    if [ -f "$ENV_FILE" ]; then
        local p
        p="$(grep -E '^CLI_PROVIDER=' "$ENV_FILE" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '[:space:]')"
        if [ -n "$p" ]; then
            echo "$p"
            return 0
        fi
    fi
    echo "agy"
}

find_agy() {
    local p
    p="$(command -v agy 2>/dev/null || true)"
    if [ -n "$p" ] && [ -x "$p" ]; then
        echo "$p"
        return 0
    fi
    for p in "$HOME/.local/bin/agy" "$HOME/.antigravity/bin/agy"; do
        if [ -x "$p" ]; then
            echo "$p"
            return 0
        fi
    done
    return 1
}

install_agy() {
    if ! command -v curl >/dev/null 2>&1; then
        warn_msg "curl is not installed; cannot auto-install Antigravity CLI (agy)."
        return 1
    fi
    info_msg "Installing Antigravity CLI (free Google AI engine)..."
    log_msg "Running official Antigravity CLI installer"
    curl -fsSL https://antigravity.google/cli/install.sh | bash >>"$LOG_FILE" 2>&1
}

# The app's own search, so that Setup and the app always agree on what is installed.
# Prints each CLI found, a tab and the command that starts it.
find_ai_clis() {
    "${PYTHON_EXE:-$VENV_PYTHON}" -I "${BACKEND_DIR}/app/cli_path.py" "$@" 2>/dev/null
}

# Asks which AI to use and sets PROVIDER. The other tools are used as they are on this computer:
# Setup installs and signs in to Antigravity only.
choose_provider() {
    local answer id name url sign_in installed
    local guide="https://github.com/ariftahab/path-of-assistant/blob/main/LOCAL-AI-GUIDE.md"
    local guide_file="${ROOT_DIR}/LOCAL-AI-GUIDE.md"
    cli_command() { awk -F '\t' -v id="$1" '$1 == id { print $2 }' <<<"$installed"; }
    cli_state() { if [ -n "$(cli_command "$1")" ]; then echo "found on this computer"; else echo "not found"; fi; }
    while true; do
        info_msg "Looking for the AI tools on this computer..."
        installed="$(find_ai_clis codex opencode claude)"
        log_msg "AI CLIs found: ${installed//$'\n'/, }"
        echo ""
        echo "  Which AI should answer your questions?"
        echo "    [1] Antigravity   free with a Google account, Setup installs it (recommended)"
        echo "    [2] Codex         your own OpenAI Codex CLI ($(cli_state codex))"
        echo "    [3] OpenCode      your own OpenCode CLI ($(cli_state opencode))"
        echo "    [4] Claude Code   your own Claude Code CLI ($(cli_state claude))"
        echo "    [5] Local AI      runs on your own computer: no account, no limits (opens the guide)"
        echo "        Guide:      ${guide}"
        if [ -f "$guide_file" ]; then echo "        Guide file: ${guide_file}"; fi
        echo "  You can change this later in the app's Settings."
        printf '  Your choice (Enter = 1): '
        read -r answer || answer=""
        case "$(printf '%s' "$answer" | tr -d '[:space:]')" in
            ""|1) PROVIDER="agy"; return 0 ;;
            2) id="codex"; name="Codex"; url="https://developers.openai.com/codex/cli"; sign_in=" login" ;;
            3) id="opencode"; name="OpenCode"; url="https://opencode.ai/docs/"; sign_in=" auth login" ;;
            4) id="claude"; name="Claude Code"; url="https://code.claude.com/docs/en/setup"; sign_in="" ;;
            5)
                info_msg "The guide opens in your browser. It uses Ollama and OpenCode. When both are ready, choose 3 here."
                info_msg "Or press Enter now and switch to it later in the app's Settings."
                if command -v xdg-open >/dev/null 2>&1; then
                    nohup xdg-open "${guide}#option-b--want-to-run-100-locally-for-0-with-zero-limits" >/dev/null 2>&1 </dev/null &
                elif command -v open >/dev/null 2>&1; then
                    open "${guide}#option-b--want-to-run-100-locally-for-0-with-zero-limits" >/dev/null 2>&1 || true
                fi
                continue
                ;;
            *) warn_msg "Please type a number from 1 to 5."; continue ;;
        esac
        if [ -z "$(cli_command "$id")" ]; then
            warn_msg "${name} was not found. Install it from ${url} and choose it again, or press Enter for Antigravity."
            continue
        fi
        if [ "$id" = "claude" ]; then
            echo ""
            echo "  Anthropic does not allow Claude Pro/Max subscriptions in third-party apps and may"
            echo "  suspend accounts. An Anthropic API key in Claude Code is the safe way."
            printf '  Use Claude Code anyway? [y/N] '
            read -r answer || answer=""
            [[ "$answer" =~ ^[[:space:]]*[yY] ]] || continue
        fi
        info_msg "If you are not signed in to ${name} yet, run this in a terminal: $(cli_command "$id")${sign_in}"
        if [ "$id" = "opencode" ]; then info_msg "With a local model no sign-in is needed."; fi
        PROVIDER="$id"
        return 0
    done
}

write_default_env() {
    if [ -f "$ENV_FILE" ]; then
        ok_msg "Keeping your existing backend/.env settings."
        return 0
    fi
    if [ ! -f "$ENV_EXAMPLE_FILE" ]; then
        die_msg "Missing backend/.env.example." "Re-extract Path of Assistant to restore the app files."
    fi
    "$VENV_PYTHON" -c '
import re, sys
src, dst, provider = sys.argv[1:4]
text = open(src, encoding="utf-8").read()
text = re.sub(r"(?m)^CLI_PROVIDER=.*$", "CLI_PROVIDER=" + provider, text)
text = re.sub(r"(?m)^AGY_FAST_MODEL=.*$", "AGY_FAST_MODEL=gemini-4-hydrogen-low", text)
text = re.sub(r"(?m)^AGY_AUTO_MODEL=.*$", "AGY_AUTO_MODEL=gemini-4-hydrogen-medium", text)
text = re.sub(r"(?m)^AGY_DEEP_MODEL=.*$", "AGY_DEEP_MODEL=gemini-4-hydrogen-high", text)
open(dst, "w", encoding="utf-8", newline="\n").write(text)
' "$ENV_EXAMPLE_FILE" "$ENV_FILE" "$PROVIDER"
    ok_msg "Created backend/.env (AI: ${PROVIDER})."
}

install_shortcuts() {
    chmod +x "${ROOT_DIR}/launch_app.sh" "${ROOT_DIR}/stop_app.sh" "${SCRIPT_DIR}/setup.sh" 2>/dev/null || true

    mkdir -p "$HOME/.local/bin"
    ln -sf "${ROOT_DIR}/launch_app.sh" "$HOME/.local/bin/path-of-assistant"
    ln -sf "${ROOT_DIR}/stop_app.sh" "$HOME/.local/bin/path-of-assistant-stop"

    if [ "$IS_MACOS" -eq 1 ]; then
        local app_bundle="$HOME/Applications/Path of Assistant.app"
        local macos_dir="${app_bundle}/Contents/MacOS"
        local res_dir="${app_bundle}/Contents/Resources"
        mkdir -p "$macos_dir" "$res_dir"

        cat > "${macos_dir}/PathOfAssistant" <<EOF
#!/usr/bin/env bash
exec "${ROOT_DIR}/launch_app.sh" "\$@"
EOF
        chmod +x "${macos_dir}/PathOfAssistant"

        local icon_key=""
        local png_icon="${ROOT_DIR}/assets/poe2-oracle.png"
        if [ -f "$png_icon" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
            local iconset_dir
            iconset_dir="$(mktemp -d "${TMPDIR:-/tmp}/poa-icon.XXXXXX")/AppIcon.iconset"
            mkdir -p "$iconset_dir"
            for sz in 16 32 128 256 512; do
                sips -z "$sz" "$sz" "$png_icon" --out "${iconset_dir}/icon_${sz}x${sz}.png" >/dev/null 2>&1 || true
            done
            if iconutil -c icns "$iconset_dir" -o "${res_dir}/AppIcon.icns" >/dev/null 2>&1; then
                icon_key=$'    <key>CFBundleIconFile</key>\n    <string>AppIcon</string>'
            fi
            rm -rf "$(dirname "$iconset_dir")"
        fi

        cat > "${app_bundle}/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>Path of Assistant</string>
    <key>CFBundleDisplayName</key>
    <string>Path of Assistant</string>
    <key>CFBundleIdentifier</key>
    <string>com.ariftahab.path-of-assistant</string>
    <key>CFBundleExecutable</key>
    <string>PathOfAssistant</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>LSUIElement</key>
    <true/>
${icon_key}
</dict>
</plist>
EOF
        ok_msg "Created ~/Applications/Path of Assistant.app and ~/.local/bin/path-of-assistant."
        return 0
    fi

    local apps_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
    local icon_path="${ROOT_DIR}/assets/poe2-oracle.png"
    mkdir -p "$apps_dir"
    cat > "${apps_dir}/path-of-assistant.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Path of Assistant
Comment=Path of Exile 2 Build & Mechanics Companion
Exec=${ROOT_DIR}/launch_app.sh
Path=${ROOT_DIR}
Icon=${icon_path}
Terminal=false
Categories=Game;Utility;
StartupNotify=false
EOF
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$apps_dir" >/dev/null 2>&1 || true
    fi
    ok_msg "Created application menu entry and ~/.local/bin/path-of-assistant."
}

# --- Main Setup Flow ---

echo "=================================================="
echo "  Path of Assistant - ${OS_LABEL} Setup"
echo "=================================================="
info_msg "Install folder: ${ROOT_DIR}"
log_msg "Starting ${OS_LABEL} setup in ${ROOT_DIR}"

# [1/5] Python 3.11+
step_msg "1/5" "Checking Python 3.11+..."
VENV_HEALTHY=0
if check_python_candidate "$VENV_PYTHON"; then
    VENV_VER="$("$VENV_PYTHON" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")')"
    VENV_HEALTHY=1
    ok_msg "Using existing app environment (Python ${VENV_VER})."
fi

PYTHON_EXE=""
if [ "$VENV_HEALTHY" -eq 0 ]; then
    PYTHON_EXE="$(find_python || true)"
    if [ -z "$PYTHON_EXE" ]; then
        HINT="$(detect_pkg_hint "python3 python3-venv python3-pip" "python" "python3 python3-pip" "python@3.12")"
        die_msg "Python 3.11 or newer was not found." "Install Python 3.11+ and re-run setup:\n  ${HINT}"
    fi
    PY_VER="$("$PYTHON_EXE" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")')"
    ok_msg "Python ${PY_VER} found (${PYTHON_EXE})."
fi

# [2/5] AI CLI & optional LuaJIT for PoB2 calc engine
step_msg "2/5" "Checking AI CLI & PoB2 calc runtime..."
PROVIDER="$(configured_provider)"
# Asked on the first setup only
if [ ! -f "$ENV_FILE" ] && [ "$NON_INTERACTIVE" -eq 0 ] && [ -t 0 ]; then
    choose_provider
fi
AGY_BIN=""
if [ "$PROVIDER" = "agy" ]; then
    AGY_BIN="$(find_agy || true)"
    if [ -z "$AGY_BIN" ]; then
        install_agy || true
        AGY_BIN="$(find_agy || true)"
    fi
    if [ -n "$AGY_BIN" ]; then
        ok_msg "Antigravity CLI found (${AGY_BIN})."
    else
        warn_msg "Antigravity CLI (agy) could not be installed automatically."
        info_msg "Install it manually with: curl -fsSL https://antigravity.google/cli/install.sh | bash"
        info_msg "Or switch to another local CLI (codex, opencode, cursor, claude, etc.) in Settings."
    fi
else
    ok_msg "Using ${PROVIDER} for the AI chat."
fi

if find_luajit; then
    ok_msg "LuaJIT (libluajit-5.1) found — PoB2 calc engine ready (Item Ratings, Upgrades, exact DPS swaps)."
else
    LUA_HINT="$(detect_pkg_hint "libluajit-5.1-2" "luajit" "luajit" "luajit")"
    warn_msg "Optional: LuaJIT (libluajit-5.1) not found. PoB2 Item Ratings / Upgrades / character DPS swap need it:"
    info_msg "  ${LUA_HINT}"
fi

# [3/5] Python venv, packages & .env
step_msg "3/5" "Setting up app environment..."
if [ "$VENV_HEALTHY" -eq 0 ]; then
    if [ -d "$VENV_DIR" ]; then
        info_msg "Recreating virtual environment..."
        rm -rf "$VENV_DIR"
    fi
    info_msg "Creating Python virtual environment..."
    if ! "$PYTHON_EXE" -m venv "$VENV_DIR" >>"$LOG_FILE" 2>&1 || [ ! -x "$VENV_PYTHON" ]; then
        # Debian/Ubuntu often omit python3-venv (ensurepip); create venv without pip and bootstrap pip directly.
        rm -rf "$VENV_DIR"
        info_msg "ensurepip not available; bootstrapping virtual environment without sudo..."
        if "$PYTHON_EXE" -m venv --without-pip "$VENV_DIR" >>"$LOG_FILE" 2>&1 && [ -x "$VENV_PYTHON" ]; then
            GET_PIP_TMP="$(mktemp "${TMPDIR:-/tmp}/poa-get-pip.XXXXXX.py")"
            if "$VENV_PYTHON" -c 'import sys, urllib.request; urllib.request.urlretrieve("https://bootstrap.pypa.io/get-pip.py", sys.argv[1])' "$GET_PIP_TMP" >>"$LOG_FILE" 2>&1 \
                && "$VENV_PYTHON" "$GET_PIP_TMP" --disable-pip-version-check >>"$LOG_FILE" 2>&1; then
                rm -f "$GET_PIP_TMP"
            else
                rm -f "$GET_PIP_TMP"
                rm -rf "$VENV_DIR"
            fi
        fi
    fi
    if [ ! -x "$VENV_PYTHON" ] || ! "$VENV_PYTHON" -m pip --version >>"$LOG_FILE" 2>&1; then
        VENV_HINT="$(detect_pkg_hint "python3-venv python3-pip" "python" "python3-virtualenv")"
        die_msg "Could not create the Python virtual environment." "Make sure Python's venv module is installed, then re-run setup:\n  ${VENV_HINT}"
    fi
fi

info_msg "Installing Python packages (first time takes 1-2 minutes)..."
"$VENV_PYTHON" -m pip install --upgrade pip --disable-pip-version-check --quiet >>"$LOG_FILE" 2>&1 || true
if ! "$VENV_PYTHON" -m pip install --disable-pip-version-check -r "$REQUIREMENTS_FILE"; then
    die_msg "Could not install Python packages." "Check your internet connection and re-run ${SCRIPT_DIR}/setup.sh."
fi
ok_msg "App packages installed."

write_default_env

# Verify frontend/out exists (prebuilt in Linux release archive; build if running from raw git checkout)
if [ ! -f "${ROOT_DIR}/frontend/out/index.html" ]; then
    if command -v npm >/dev/null 2>&1; then
        info_msg "Building web interface (frontend/out not found)..."
        (
            cd "${ROOT_DIR}/frontend"
            if [ ! -d "node_modules" ]; then
                npm ci --no-audit --no-fund
            fi
            NEXT_PUBLIC_API_URL="" npm run build
        ) || die_msg "Frontend build failed." "Run 'cd frontend && npm install && NEXT_PUBLIC_API_URL=\"\" npm run build' manually."
        ok_msg "Web interface built."
    else
        die_msg "Missing prebuilt frontend/out and npm is not installed." \
            "Download PathOfAssistant-linux.tar.gz from GitHub Releases (no Node.js needed), or install Node.js 20+."
    fi
fi

# [4/5] Google Sign-In (only when using agy)
step_msg "4/5" "Checking AI sign-in..."
if [ "$PROVIDER" != "agy" ] || [ -z "$AGY_BIN" ]; then
    info_msg "Skipping Antigravity sign-in (provider=${PROVIDER})."
elif [ "$SKIP_LOGIN" -eq 1 ]; then
    info_msg "Skipping sign-in (--skip-login). Run 'agy login' whenever ready."
else
    SIGNED_IN=0
    if "$AGY_BIN" login --status >/dev/null 2>&1; then
        SIGNED_IN=1
        ok_msg "Already signed in to Google."
    elif [ "$NON_INTERACTIVE" -eq 1 ] || [ ! -t 0 ]; then
        warn_msg "Not signed in to Antigravity yet. Run 'agy login' in a terminal to enable AI chat."
    else
        echo ""
        echo "  A browser window will open so you can sign in with your free Google account."
        echo "  No paid AI subscription or API key is needed."
        echo ""
        LOGIN_ARGS=(login)
        while [ "$SIGNED_IN" -eq 0 ]; do
            "$AGY_BIN" "${LOGIN_ARGS[@]}" || true
            if "$AGY_BIN" login --status >/dev/null 2>&1; then
                SIGNED_IN=1
                ok_msg "Signed in to Google."
                break
            fi
            echo ""
            echo "  Sign-in did not finish. What would you like to do?"
            echo "    [Enter] Try again in the browser"
            echo "    [C]     Sign in with a code (open a link yourself, then paste the code here)"
            echo "    [N]     Skip for now"
            printf '  Your choice: '
            read -r answer || answer="n"
            if [[ "$answer" =~ ^[nN] ]]; then
                warn_msg "Skipped sign-in for now. You can sign in later in the app's chat."
                break
            fi
            # Re-chosen on every failure, so Enter goes back to the browser after a code attempt
            if [[ "$answer" =~ ^[[:space:]]*[cC] ]]; then
                LOGIN_ARGS=(login --no-browser)
            else
                LOGIN_ARGS=(login)
            fi
        done
    fi
fi

# [5/5] Shortcuts & Launch
step_msg "5/5" "Finishing up..."
if [ "$SKIP_SHORTCUTS" -eq 0 ]; then
    install_shortcuts
fi

if [ "$SKIP_LAUNCH" -eq 0 ]; then
    info_msg "Starting Path of Assistant..."
    "${ROOT_DIR}/launch_app.sh"
    echo ""
    echo "All done! Path of Assistant is ready at http://127.0.0.1:8765"
    echo "Launch anytime from your Applications menu or by running: path-of-assistant"
    log_msg "Setup finished."
else
    ok_msg "Setup complete."
    log_msg "Setup finished (--skip-launch)."
fi
