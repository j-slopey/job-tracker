"""`python -m jobtracker` — serve the app on config.HOST:config.PORT (no reload)."""

from __future__ import annotations

import uvicorn

from . import config
from .app import create_app


def main() -> None:
    uvicorn.run(create_app(), host=config.HOST, port=config.PORT)


if __name__ == "__main__":
    main()
