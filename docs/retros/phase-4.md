# Retro — Phase 4: autonomy, scheduling, fail-closed operations

**Tag:** `v1.0`

## What shipped

`.github/workflows/trading.yml` (cron + manual dispatch, autonomous mode,
commits the report and audit DB, pushes), `src/ops.py` (`is_halted()` kill
switch, `escalate()` → GitHub Issue in CI / stdout locally), idempotency via
`runs.run_id` + `already_executed_today()` in `src/storage/db.py`,
`docs/failure-drills.md` (five drills run against the live pipeline, not just
described).

## Design decisions and why

- **`data.sqlite` moved from gitignored to committed.** Idempotency and "replay
  any day" both require state that survives between runs. On GitHub-hosted
  runners, every scheduled job starts from a fresh `actions/checkout` — a
  gitignored DB would silently reset every single day, which defeats the
  duplicate-trigger guard and makes the "audit trail" a lie for anything
  running unattended. Committing a small SQLite file is an unusual choice for
  a "real" system (binary diffs, no concurrent-writer story) but is the
  right trade-off at this scale: one writer, one file, small enough that git
  overhead doesn't matter, and it makes the audit history literally visible
  in `git log` rather than living only inside a CI runner that gets thrown
  away. A production system would swap this for a real database without
  changing anything in `src/storage/db.py`'s call sites.
- **The kill switch is checked before `load_limits()`, before any network
  call.** `orchestrator.run()`'s first line is `if is_halted(): return [...]`.
  Halting the system costs zero API calls and zero dependency on any external
  service being reachable — it works even if Alpaca and Anthropic are both
  down, which is exactly when you'd most want a kill switch to still work.
- **Escalation delivery failure doesn't crash the run.** `ops.escalate()`
  wraps the `gh issue create` call in a broad except and falls back to
  printing. A GitHub API hiccup while trying to *report* that something needs
  human attention should not itself become an unhandled exception — the
  trade was already correctly not placed by the time `escalate()` runs; all
  that's left is best-effort notification.
- **CI cron is pinned to EST, not DST-aware.** GitHub Actions cron is UTC-only
  with no timezone parameter. A ~1 hour drift during EDT (mid-March–early
  November) was accepted rather than adding a timezone library or a second
  cron entry — noted directly in the workflow file's comments rather than
  silently left for someone to discover.

## Honest status against the phase's acceptance criteria

The spec's Phase 4 acceptance criteria are: **10 consecutive scheduled runs
with zero manual intervention except escalations, at least 3 failure drills
documented, kill switch tested.**

- Failure drills: **done** — five, not three, run live and documented in
  `docs/failure-drills.md`.
- Kill switch: **done** — drilled live, see the same document.
- 10 consecutive unattended scheduled runs: **not yet true.** The workflow is
  implemented, and every component it depends on (orchestrator, Guardian,
  reporter, kill switch, idempotency) has been exercised live in this build
  session — but "10 market days of the actual GitHub Actions cron firing
  unattended" is a claim about elapsed calendar time with the repo secrets
  configured, which this session cannot manufacture. The honest framing for
  now: **v1.0's code and safety mechanisms are complete and drilled; the
  unattended operational track record starts accumulating once the repo
  secrets (`ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `ANTHROPIC_API_KEY`) are
  added and the schedule is live.** That's a to-do for the repo owner, not a
  gap in the code.
