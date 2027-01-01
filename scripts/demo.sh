#!/usr/bin/env bash
# Comack demo: one command from a fresh clone to a comic in the browser.
#
# Runs the server in demo mode (DEMO_MODE=true): a canned transcript, a canned
# script and drawn stand-in panels. No LLM, no GPU, no model download, no
# microphone. The first run needs the network once: pip installs the light
# core, and the privacy scrambler fetches its NLTK word lists.
#
# The demo keeps its own settings file and data directory (data/demo/), so a
# real .env and real data/ in this checkout are never read or written.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: scripts/demo.sh [--port N]

Start Comack in demo mode and print the dashboard URL.

  --port N     listen on port N instead of the demo settings' PORT (8000)
  -h, --help   show this help

The first run creates .venv and installs the light core (no torch, no
diffusers). Demo settings and data live in data/demo/; delete that directory
to start the demo over.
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
        "$VENV_PY" -m pip install -e "$ROOT"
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
PORT=8000
# Skip the first-run wizard: there is nothing to configure.
ONBOARDED=true
# Show each comic as soon as it is drawn.
SNEAKY_SILENCE_SECONDS=0
# No endpoints: nothing leaves this machine.
LLM_URL=
FLUX_API_URL=
EOF
}

demo_port() {
    if [ -n "$PORT_OVERRIDE" ]; then
        printf '%s' "$PORT_OVERRIDE"
        return 0
    fi
    local port
    port="$(sed -n 's/^PORT=//p' "$DEMO_ENV" | tail -n 1 | tr -d '[:space:]')"
    printf '%s' "${port:-8000}"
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
echo "   Dashboard: http://$DEMO_HOST:$(demo_port)/"
echo "   Settings:  $DEMO_ENV"
echo "   Stop with Ctrl-C."
exec "$VENV_PY" -m server ${server_args[@]+"${server_args[@]}"}
