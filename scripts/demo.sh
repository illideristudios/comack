#!/usr/bin/env bash
# Comack demo: one command from a fresh clone to a comic in the browser.
#
# Runs the server in demo mode (DEMO_MODE=true): a canned transcript, a canned
# script and drawn stand-in panels. No LLM, no GPU, no model download, no
# microphone. The first run needs the network once: pip installs the light
# core, and the privacy scrambler fetches its NLTK word lists.
#
# The demo keeps its own settings file and data directory (data/demo/), so a
# real .env and real data/ in this checkout are never read or written. The
# settings are written there, not shipped as presets/demo.env, because every
# file in presets/ is offered as a hardware profile by the setup wizard.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: scripts/demo.sh [--port N]

Start Comack in demo mode and print the dashboard URL.

  --port N     listen on port N instead of the demo settings' PORT (8000)
  -h, --help   show this help

The first run creates .venv and installs the light core (no torch, no
diffusers). Demo settings (data/demo/demo.env) and data live in data/demo/;
delete that directory to start the demo over. HOST and PORT come from that
file, or from the environment when exported there.
EOF
}

PORT_OVERRIDE=""
while [ $# -gt 0 ]; do
    case "$1" in
        --port)
            if [ $# -lt 2 ]; then
                echo "error: --port needs a value" >&2
                exit 2
            fi
            PORT_OVERRIDE=$2
            shift
            ;;
        -h | --help) usage; exit 0 ;;
        *)
            echo "error: unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

VENV_PY="$ROOT/.venv/bin/python"
DEMO_DIR="$ROOT/data/demo"
DEMO_ENV="$DEMO_DIR/demo.env"
DEMO_HOST="127.0.0.1"
DEMO_PORT="8000"

# pip when the venv has it; uv for a venv made by `uv venv`, which has none.
install_editable() {
    if "$VENV_PY" -m pip --version >/dev/null 2>&1; then
        "$VENV_PY" -m pip install -e "$1"
    elif command -v uv >/dev/null 2>&1; then
        uv pip install --python "$VENV_PY" -e "$1"
    else
        echo "error: .venv has no pip, and uv is not on PATH, so Comack cannot be installed into it." >&2
        echo "       Run '$VENV_PY -m ensurepip', or remove .venv and re-run." >&2
        exit 1
    fi
}

ensure_venv() {
    if [ ! -x "$VENV_PY" ]; then
        if ! command -v python3 >/dev/null 2>&1; then
            echo "error: python3 not found. Install Python 3.11 or newer and re-run." >&2
            exit 1
        fi
        if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
            echo "error: Python 3.11 or newer is required; python3 is $(python3 --version 2>&1)." >&2
            exit 1
        fi
        echo "== Creating .venv (first run only)"
        python3 -m venv "$ROOT/.venv"
    fi
    # Installed-package metadata is the "already done" marker, so a first run
    # whose install failed or was interrupted is finished by the next one.
    if ! "$VENV_PY" -c 'import importlib.metadata as m; m.version("comack")' >/dev/null 2>&1; then
        echo "== Installing the light core into .venv"
        install_editable "$ROOT"
    fi
}

# Written once; later edits (yours, or the dashboard's Settings page) are kept.
seed_demo_settings() {
    mkdir -p "$DEMO_DIR"
    if [ -f "$DEMO_ENV" ]; then
        return 0
    fi
    cat > "$DEMO_ENV" <<EOF
# Comack demo settings, written by scripts/demo.sh. Delete data/demo/ to reset.
# Every pipeline stage left on 'auto' resolves to its offline stand-in.
DEMO_MODE=true
# Loopback only: the demo has no access token.
HOST=$DEMO_HOST
PORT=$DEMO_PORT
# Skip the first-run wizard: there is nothing to configure.
ONBOARDED=true
# Show each comic as soon as it is drawn.
SNEAKY_SILENCE_SECONDS=0
# No endpoints: nothing leaves this machine.
LLM_URL=
FLUX_API_URL=
EOF
}

# What the server will use for a setting: the exported environment variable,
# else the demo settings file, else the default. Usage: demo_setting NAME DEFAULT
demo_setting() {
    local value="${!1:-}"
    if [ -z "$value" ]; then
        value="$(sed -n "s/^$1=//p" "$DEMO_ENV" | tail -n 1 | tr -d "[:space:]\"'")"
    fi
    printf '%s' "${value:-$2}"
}

# Where a browser on this machine reaches the server.
demo_url() {
    local host port
    host="$(demo_setting HOST "$DEMO_HOST")"
    port="${PORT_OVERRIDE:-$(demo_setting PORT "$DEMO_PORT")}"
    case "$host" in
        0.0.0.0) host="127.0.0.1" ;;  # every IPv4 interface: loopback is one of them
        ::) host="::1" ;;             # every IPv6 interface; the bind is IPv6 only, so not 127.0.0.1
    esac
    case "$host" in
        *:*) host="[$host]" ;;        # an IPv6 address in a URL goes in brackets
    esac
    printf 'http://%s:%s/' "$host" "$port"
}

ensure_venv
seed_demo_settings

# These two decide where the server reads settings and keeps data; they must
# be real environment variables (the server ignores them inside a .env file).
export COMACK_DATA_DIR="$DEMO_DIR"
export COMACK_ENV_FILE="$DEMO_ENV"

server_args=()
if [ -n "$PORT_OVERRIDE" ]; then
    server_args+=(--port "$PORT_OVERRIDE")
fi

echo "== Comack demo: no LLM, GPU or model download needed"
echo "   Dashboard: $(demo_url)"
echo "   Settings:  $DEMO_ENV"
echo "   Stop with Ctrl-C."
exec "$VENV_PY" -m server ${server_args[@]+"${server_args[@]}"}
