"""`python -m jobtracker` — serve the app (no reload).

Local only by default. LAN: `JOBTRACKER_HOST=0.0.0.0 python -m jobtracker`; other devices sign in once
with the link from `python -m jobtracker --link`.
"""

from __future__ import annotations

import sys

import uvicorn

from . import config
from .app import create_app, token_path
from .security import load_or_create_token


def access_links() -> list[str]:
    token = load_or_create_token(token_path(config.db_path()))
    names = sorted(config.lan_names(), key=lambda n: (not n[0].isdigit(), n))
    return [f"http://{n}:{config.PORT}/login?token={token}" for n in names]


def main() -> None:
    if "--link" in sys.argv[1:]:
        print("Open one of these once on each device (keep them private):")
        for link in access_links():
            print("  " + link)
        return
    if config.LAN_MODE:
        print(
            f"LAN mode: listening on {config.HOST}:{config.PORT}. "
            "Other devices need the access link: python -m jobtracker --link",
            flush=True,
        )
    uvicorn.run(create_app(), host=config.HOST, port=config.PORT)


if __name__ == "__main__":
    main()
