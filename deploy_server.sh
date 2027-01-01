#!/usr/bin/env bash
# Copy this checkout to a host you control (rsync over SSH). Nothing is
# installed or started on the target; the follow-up commands are printed.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./deploy_server.sh [-n|--dry-run] [-y|--yes] USER@HOST DEST_DIR

Rsync this checkout to DEST_DIR on USER@HOST.

  USER@HOST      a LAN name, an IP, or a Tailscale hostname,
                 e.g. comack@myhost.tail1234.ts.net or comack@192.168.1.20
  DEST_DIR       directory on the target, e.g. /home/comack/comack

  -n, --dry-run  show what would be copied; change nothing on the target
  -y, --yes      do not ask for confirmation
  -h, --help     show this help

Never copied: .env (the target keeps its own settings), data/, .venv, .git,
firmware/, tests/ and local caches.
EOF
}

DRY_RUN=0
ASSUME_YES=0
positional=()
while [ $# -gt 0 ]; do
    case "$1" in
        -n | --dry-run) DRY_RUN=1 ;;
        -y | --yes) ASSUME_YES=1 ;;
        -h | --help) usage; exit 0 ;;
        -*)
            echo "error: unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
        *) positional+=("$1") ;;
    esac
    shift
done

if [ "${#positional[@]}" -ne 2 ]; then
    echo "error: expected USER@HOST and DEST_DIR" >&2
    usage >&2
    exit 2
fi
DEST_HOST="${positional[0]}"
DEST_DIR="${positional[1]}"

# Always sync this checkout, whatever directory the script was called from.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

rsync_args=(-avz)
if [ "$DRY_RUN" -eq 1 ]; then
    rsync_args+=(--dry-run)
fi
# rsync takes the first matching rule: keep .env.example (the template
# setup.sh seeds the target's .env from) ahead of the '.env.*' exclude.
rsync_args+=(--include .env.example)
for excluded in .env '.env.*' .venv .venv_pio .git .claude firmware tests data/ \
    node_modules __pycache__ '*.egg-info' .pytest_cache .ruff_cache \
    .coverage coverage.xml htmlcov comack.service.rendered .DS_Store; do
    rsync_args+=(--exclude "$excluded")
done

echo "Source:      $ROOT/"
echo "Destination: $DEST_HOST:$DEST_DIR"
if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run: nothing will be changed on $DEST_HOST."
elif [ "$ASSUME_YES" -ne 1 ]; then
    reply=""
    read -r -p "Proceed? [y/N] " reply || true
    case "$reply" in
        y | Y | yes | YES) ;;
        *)
            echo "Aborted; nothing was copied." >&2
            exit 1
            ;;
    esac
fi

rsync "${rsync_args[@]}" ./ "$DEST_HOST:$DEST_DIR"

if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run complete."
    exit 0
fi
echo "Sync complete."
echo "On $DEST_HOST, you can run:"
echo "  cd $DEST_DIR && cp -n .env.example .env && docker compose up -d --build"
echo "or set up the systemd service:"
echo "  cd $DEST_DIR && ./scripts/setup.sh --ai   # venv, full AI stack, .env, rendered unit; re-run safe"
echo "  sudo systemctl enable --now comack"
