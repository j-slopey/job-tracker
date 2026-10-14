# Job Tracker

Local web app over the weekly job reports in `~/job-reports/` (written by the Hermes `jobsearch` profile).

- **Jobs**: every job from every report's tables and numbered pick cards, deduped by posting URL, with `date found` (first report) and `last seen`. Sort, text filter, verdict and date-found filters.
- **Reports**: the raw reports, rendered (raw HTML disabled; scraped text is untrusted).

Plan: `docs/plans/v1-plan.md` · API contract: `docs/api.md`.

## Run

```bash
scripts/start.sh             # install deps if needed, rebuild the UI if it changed, serve on the LAN
scripts/start.sh --local     # same, but 127.0.0.1 only
scripts/start.sh --rebuild   # force a frontend rebuild
scripts/start.sh --link      # print the sign-in links for other devices (starts nothing)
scripts/dev.sh               # development: backend + Vite hot reload → http://127.0.0.1:5173
```

`start.sh` works from any directory and serves everything (API + UI) at http://127.0.0.1:8765, plus
`http://<this machine's IP>:8765` for other devices (see below). It creates `backend/.venv` and runs
`npm ci` when needed (also when `backend/pyproject.toml` or `frontend/package-lock.json` change),
runs `npm run build` only when `frontend/` sources are newer than `frontend/dist`, and refuses to
start if the port is taken. Ctrl-C stops it. It honours `JOBTRACKER_PORT` and `JOBTRACKER_HOST`.
Both scripts run Python with `PYTHONPATH` unset.

`dev.sh` runs the backend on 127.0.0.1:8765 and Vite on 127.0.0.1:5173 (it proxies `/api`) in one
terminal; Ctrl-C stops both. The ports are fixed, so stop any running `start.sh` first.

New reports are picked up at startup or with the **Rescan reports** button.

### Run in the background at boot (systemd user service)

```bash
scripts/install-service.sh              # write ~/.config/systemd/user/jobtracker.service, enable + start it (LAN)
scripts/install-service.sh --local      # same, 127.0.0.1 only
scripts/install-service.sh --uninstall  # stop, disable, delete
```

The service runs `scripts/start.sh`, so a restart also installs changed dependencies and rebuilds the UI.
Re-run the installer after moving the repo or upgrading Node/Python/Hermes (it records their paths).
Boot start without logging in needs lingering: `sudo loginctl enable-linger $USER` (once).

```bash
systemctl --user status jobtracker      # running? recent log lines
systemctl --user restart jobtracker     # serve the latest code (after git pull / merge)
systemctl --user stop jobtracker        # stop until next boot (start: systemctl --user start jobtracker)
systemctl --user disable jobtracker     # don't start at boot (undo: systemctl --user enable jobtracker)
journalctl --user -u jobtracker -f      # follow logs
```

Stop the service before `scripts/dev.sh` or a manual `start.sh`; they need the same port.

### Manual steps (fallback)

```bash
cd frontend && npm install && npm run build      # once, and after UI changes
cd ../backend && python3 -m venv .venv && env -u PYTHONPATH .venv/bin/pip install -e '.[dev]'
env -u PYTHONPATH .venv/bin/python -m jobtracker  # http://127.0.0.1:8765
```

Dev UI with hot reload: keep the backend running, then `cd frontend && npm run dev` → http://127.0.0.1:5173.

## Use from other devices on your network

```bash
JOBTRACKER_HOST=0.0.0.0 env -u PYTHONPATH .venv/bin/python -m jobtracker   # listen on the LAN
env -u PYTHONPATH .venv/bin/python -m jobtracker --link                     # print sign-in links
```

Open one of the printed links once on each phone or laptop. It sets a long-lived cookie, and after that
`http://<this machine's IP>:8765` just works. This machine itself never needs the link.
- The token is in `data/access_token` (mode 0600). To revoke all devices, delete the file and restart;
  a new token is created.
- Extra names (e.g. a DNS name): `JOBTRACKER_LAN_NAMES=jobs.home.arpa`.
- Traffic is plain HTTP, so don't use this on untrusted Wi-Fi.

## Test

```bash
cd backend && env -u PYTHONPATH .venv/bin/pytest -q && env -u PYTHONPATH .venv/bin/ruff check .
cd frontend && npm run build && npm run lint
```

`env -u PYTHONPATH` matters inside Hermes sessions: Hermes exports a PYTHONPATH that shadows this venv.

## Settings (env vars)

`JOBTRACKER_REPORTS_DIR` (default `~/job-reports`), `JOBTRACKER_DB` (default `data/jobtracker.db`),
`JOBTRACKER_PORT` (default 8765).

Add job by URL (`+ Add job`): `JOBTRACKER_EXTRACT_MODEL` (default `claude-haiku-5-5`, run through
`hermes -p jobsearch chat` with no tools), `JOBTRACKER_EXTRACT_LLM=0` to skip the model (ATS APIs + JSON-LD
only). The worker instructions for resume runs are editable templates in `backend/jobtracker/briefs/`.

## Security model

Binds 127.0.0.1 by default. Every request needs an allowlisted `Host` (DNS-rebinding defence).
Requests from other devices also need the access-token cookie. Mutating requests also need an
allowlisted `Origin` and `Content-Type: application/json`. This matters because v1.1 adds a button
that starts a Hermes agent.
