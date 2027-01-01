# Time Tracker

Self-hosted time tracker: `agent/` (PyQt6 desktop), `backend/` (FastAPI, Postgres, MinIO),
`dashboard/` (React). `SPEC.md` is the source of truth for intended behaviour.

Follow these practices for every change:

@CONTRIBUTING.md

When working here:

- Run `python scripts/check.py` before saying a change is done, and report its real result.
- For a bug, write the test and watch it fail before changing the code.
- If the code and `SPEC.md` disagree, say so instead of silently picking one.
- `agent/agent.db`, `agent/agent.env`, `agent/spool/` and `.env` hold the user's real data.
  Do not modify them, and do not print secrets.
