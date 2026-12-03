# CI checks (lint, types, tests, coverage) — design

## Why
Club staff will start contributing soon. Every PR should prove it passes the same
checks the maintainer runs locally, and `main` should be unmergeable otherwise —
stricter workflow even while solo.

## Goals
- One promise for contributors: if `mise run lint`, `mise run check`, `mise run test`
  pass locally, CI passes.
- Required checks on PRs to `main`: lint + format, type/system checks, missing
  migrations, unit tests, coverage floor.
- Coverage visible on every run (job summary), with a floor that fails the build
  if coverage drops below today's level.

## Non-goals
- Playwright e2e in CI (stable locally; revisit later).
- Codecov or any external coverage service.
- Self-hosted runners (repo is public → hosted runner minutes are free).
- Changing `container.yml`.

## Anti-goals
- Flaky or slow CI that teaches contributors to ignore red checks.
- CI running commands that differ from the local mise tasks.

## Approaches considered
- **A. One `ci.yml`, parallel `server` and `web` jobs, coverage floor** — chosen.
  Fast (~3–5 min), strict where it matters, no external services.
- B. A + e2e on every PR — rejected for now: slowest and most fragile part.
- C. A + Codecov — rejected: extra account/token for a nice-to-have.

## Design
- `.github/workflows/ci.yml`, triggers: `pull_request`, `push` to `main`.
  `concurrency` group per ref with `cancel-in-progress: true`. Job timeouts.
- Tool versions come from `mise.toml` via `jdx/mise-action` (cached); pnpm store
  and uv cache cached.
- **server job**: Postgres service container; env `DB_*` pointing at it.
  Steps: `ruff check`, `ruff format --check`, `manage.py check`,
  `manage.py makemigrations --check --dry-run`, tests under `coverage`.
- **web job**: install deps + Playwright Chromium (vitest browser mode),
  `lint`, `check`, vitest `--run --coverage`.
- **Coverage**: server via `coverage.py` (new dev dep, config in
  `pyproject.toml`, `fail_under`); web via existing `@vitest/coverage-v8`
  config, `thresholds` in `vite.config.ts`. Floors = current measured totals,
  rounded down to whole percent. Text report appended to `$GITHUB_STEP_SUMMARY`.
- Mise tasks: add `format:check` (server) and `test:coverage` (server, web) so CI
  and local share commands; root tasks wire them up.

## Before CI
Run every suite locally first; fix anything already red so CI starts green.

## Left to the builder / maintainer
- Exact env vars Django needs at test time (beyond `DB_*`).
- Enabling branch protection on `main` (require `server` + `web` checks) is a
  repo setting — maintainer does it, or approves doing it via `gh`.
