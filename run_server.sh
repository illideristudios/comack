#!/usr/bin/env bash
# Run the Comack server in the foreground from this checkout's venv.
# The bind address and port come from the HOST / PORT settings (.env).
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./run_server.sh [--dev]

  --dev        restart on code changes (uvicorn --reload); development only
  -h, --help   show this help
EOF
}

server_args=()
while [ $# -gt 0 ]; do
    case "$1" in
        --dev) server_args+=(--reload) ;;
        -h | --help) usage; exit 0 ;;
        *)
            echo "error: unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

cd "$(dirname "${BASH_SOURCE[0]}")"

if [ ! -x ".venv/bin/python" ]; then
    echo "error: no virtual environment here (.venv/bin/python is missing)." >&2
    echo "       Run ./scripts/setup.sh first, or ./scripts/demo.sh to just try it." >&2
    echo "       Comack installed in another environment? Start it there with: python -m server" >&2
    exit 1
fi

echo "=== Starting Comack Server ==="
exec .venv/bin/python -m server ${server_args[@]+"${server_args[@]}"}
