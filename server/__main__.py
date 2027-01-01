"""
`python -m server`: start the Comack server on the configured HOST and PORT.

The one launcher systemd, Docker and the run scripts share, so the bind
address comes from the same validated settings as everything else.
"""
import argparse
from typing import Sequence

import uvicorn

from server.config import settings

APP = "server.main:app"


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m server", description="Run the Comack server.")
    parser.add_argument("--host", default=None, help="bind address (default: the HOST setting)")
    parser.add_argument("--port", type=int, default=None, help="bind port (default: the PORT setting)")
    parser.add_argument("--reload", action="store_true", help="restart on code changes (development)")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    args = _parse_args(argv)
    uvicorn.run(
        APP,
        host=args.host if args.host is not None else settings.HOST,
        port=args.port if args.port is not None else settings.PORT,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
