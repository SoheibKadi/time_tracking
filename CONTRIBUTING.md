# Engineering practices

This app produces invoices and evidence that clients rely on. Losing time, billing it
twice, or exposing screenshots are the failures that matter most.

## Before every commit

```bash
pip install -r backend/requirements.txt -r tests/requirements.txt   # once
cd dashboard && npm ci && cd ..                                     # once
python scripts/check.py                                             # or: make check
```

CI runs the same script, plus the dashboard build, the backend image build and the
migrations on real Postgres. Do not commit or merge with a failing check, and do not
skip, delete or loosen a check to make it pass.

## Rules

1. **Failing test first.** A bug fix starts with a test that fails because of the bug.
   A feature comes with tests for its behaviour in `SPEC.md`.
2. **Test the failure paths.** For anything that crosses the network or a thread, cover
   timeouts, 4xx/5xx, being offline, retries, restart, quit and sleep, not just success.
3. **Never lose or duplicate time.** Uploads are safe to repeat, each result is saved as
   it happens, and only a permanent rejection stops retries. The user sees failures.
4. **The server trusts nobody.** Validate ranges, order, size and state in the API even
   if the agent or dashboard already does. Check before writing to storage.
5. **Both sides of a contract change together.** When a route, field or setting changes,
   update backend, agent, dashboard and docs, and test the two sides against each other.
   A field that is sent must be stored; a setting that is shown must do something.
6. **Privacy fails closed.** If we cannot tell whether something is sensitive, hide it.
   Nothing is captured after pause, stop or quit.
7. **Secure defaults.** No working default passwords, no unescaped templates, no secrets
   in git or logs, no public port that is not needed.
8. **No silent failures.** Do not swallow exceptions; log them and show the user anything
   that affects their hours.
9. **Tests never touch real data.** No real `agent.db`, `agent.env`, screen or input.
10. **Keep known debt visible.** Exceptions live in `ruff.toml` and `scripts/check.py`
    with a reason, and are removed by the change that fixes them.

## Definition of done

- [ ] `python scripts/check.py` passes.
- [ ] New behaviour and its failure paths are tested.
- [ ] Database changes have a migration with a working downgrade.
- [ ] `SPEC.md` and `README.md` match the code. A phase item is ticked only when it works
      and is tested.
- [ ] Changes to URLs, storage, auth or deployment were tried from a **second device**,
      not only `localhost`.
- [ ] The diff was reviewed against the rules above.

## Workflow

Work on a branch, one concern per pull request, and merge when CI is green. The weekly
dependency audit is triaged when it fails: upgrade, or write down why it does not apply.
