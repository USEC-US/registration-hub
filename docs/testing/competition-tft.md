# Operating and testing TFT competitions

TFT stages play 8-player lobbies scored by placement points instead of head-to-head matches. This guide covers the first slice from the [engine design](../superpowers/specs/2026-12-02-tft-engine-design.md) and the [seeding design](../superpowers/specs/2026-12-02-tft-seeding-design.md): individual (solo) divisions only, any number of ordered TFT stages, and a final that names the champion by points or by Checkmate.

## Rules in brief

- A TFT stage needs an individual division (one player per entry) and 6 to 1,024 selected entrants for the first stage. Later stages take the immediately preceding stage's qualifiers.
- Lobbies hold 8 players. A field not divisible by 8 is split into balanced lobbies of 6 to 8; a short lobby loses its top placements (7 players: no 1st; 6 players: no 1st or 2nd). In-game placement is entered, recorded placement and points are derived from it.
- Stage settings: game count (1–20), optional re-seed interval R (fewer than the game count), snake or stacked seed placement, an eight-value points table (default 8 to 1), Top-N advancement overall or per lobby, tiebreak preset (Simple or Riot) and carried points from a preceding TFT stage.
- Per-lobby advancement cannot be combined with re-seeding between games.
- The last stage has no advancement; once every game is recorded it declares the champion from the standings.
- **Checkmate** (optional, final stage only): set a threshold and the game count becomes the maximum. The stage needs exactly 8 players in one lobby and no re-seeding. A player whose standings points (carried points included) are at or above the threshold before a game is *checked*; a checked player who finishes that game in-game 1st wins at once and the stage completes. The game where a player crosses the threshold does not count. In a short lobby (after a withdrawal) in-game 1st still counts, although it scores as recorded 2nd. If nobody checkmates within the maximum, points and the tiebreak preset decide. The Checkmate winner ranks 1st; everyone else stays in points order, and checked players are always above unchecked ones because points only grow.
- Rotation 1 is a saved random draw. With R set, rotation N+1 is seeded from current standings after every game of rotation N is recorded, as a private preview that is published separately.
- The organizer UI is English. Public lobbies, standings, status labels and Changes are English and Vietnamese.

## Organizer workflow

1. **Stage setup.** Create the competition for the division, configure each stage in order (name, games, R, placement, points, Top-N, tiebreak, carry points), and select the approved entrants. Configure the whole plan before publishing; publication locks stage order, formats, points and quotas. The rules panel and a points-table warning show what is saved.
2. **Draw and publish.** For stage 1 use **Seed the bracket** (**Save and preview bracket**) to save one random draw; later stages use **Generate next stage draw**. Review the private lobbies, then **Publish saved draw**. Rotation 1 is not redrawn after publication. Prefer drawing after check-in closes.
3. **Record games.** Each lobby card lists its games. **Record game** shows one placement select per seated player (1 to the lobby's size, once each) with the recorded placement and points beside each option. A lobby's games must be recorded in order. Public lobbies and standings update on every recorded game.
4. **Re-seed.** When every game of the current rotation is recorded, **Generate next TFT rotation** seeds the next rotation from standings as a private preview (regenerating replaces an unpublished preview). **Publish saved TFT rotation** makes it current. A stale preview, or one containing an ineligible player, must be regenerated.
5. **No-shows and withdrawals.** Withdraw or disqualify the entrant from the Entrants tab. The published rotation is never redrawn: the lobby plays short, and the entrant is excluded from the next re-seed. If a lobby falls below 6 players before its next game, its card offers **Move a player here**, a single targeted move of the lowest-seeded player in the largest lobby (only when that lobby has 7 or more players). Review and confirm it with an optional private reason; the move is never automatic and may be declined.
6. **Handoff.** When the stage is complete and its cutoff resolves, select the next stage and **Generate next stage draw**. Qualifiers are ordered by stage standing (per-lobby stages: lobby rank first, then standing), become the next stage's seeds and are placed with its own method. Review, then **Publish saved draw**. A mismatch between qualifiers and the quota blocks generation with an explanation.
7. **Final and champion.** Record the final's games the same way. After the last game the stage completes and the champion is the top of the standings (Riot tiebreaks, carried points included when configured). On a Checkmate final the standings mark checked players, a notice names the winner and game, and no further games can be recorded once someone checkmates.
8. **Corrections.** Open **Correct game** on a recorded game, change the placements and **Preview correction**. The impact screen lists standings changes, rotations to be regenerated, qualification and champion changes and games reset in downstream draws. Enter a private reason and **Confirm correction**. Played rotations keep their lobbies; standings, later seeds, qualification and the champion are recalculated. On a Checkmate final a correction can undo the Checkmate (the stage reopens and play continues) or create an earlier one; the earliest Checkmate always decides, and games recorded after it stay in history and in the points. Public Changes shows that the game was corrected (never the reason).

## Synthetic browser fixture

`server/e2e/serve.py` `seed()` builds, in its disposable database, the division `tft-journey` of the `tft-journey-test` tournament: 16 approved solo players (TFT Player 01 to 16), stage 1 "Qualifiers" (2 games, R = 1, overall Top 8, Simple tiebreaks, snake placement) and stage 2 "Final" (2 games, no re-seed, Riot tiebreaks, carried points on). The seed uses the real `create_competition`, `configure_tft`, `select_entrants` and `save_tft_draw` commands and stops at the saved, unpublished draw. Existing fixtures are untouched. All names are fictional.

`web/e2e/django/tft.spec.ts` then drives the organizer UI from that state, with no seed-side shortcuts:

1. log in as the journey organizer and open the competition;
2. publish the stage 1 draw;
3. record every game of rotation 1 (two lobbies), generate and publish rotation 2, record its two games;
4. select the Final, generate and publish the handoff draw (top 8);
5. record both final games, then correct the second one through preview and confirm with a private reason;
6. on the public page, in `en` and `vi`: the Final's lobbies, standings with the Carried column, the champion (the standings leader), the correction entry in Changes without its private reason, and the qualifier stage's published rotation.

## Evidence

Run on 2026-12-02 on branch `feat/tft-engine` against the PostgreSQL 18 container already used for development (the browser harness creates and destroys its own uniquely named test database and temporary media).

```sh
cd web
pnpm exec playwright test -c playwright.django.config.ts e2e/django/tft.spec.ts
```

- Before the seed existed the journey failed at its first step (the TFT Journey Test competition link was not found). With the seed: **1 passed** (16.4s, 17.5s on two runs; about one minute including starting both servers). Servers were stopped by the harness and no process was left running.

```sh
cd server
TURNSTILE_SECRET_KEY=1x0000000000000000000000000000000AA uv run python manage.py test --noinput
uv run ruff check .
cd ../web
pnpm check
pnpm vitest run
pnpm lint
```

- Backend (whole suite, serial): 900 tests in 779.0s, `FAILED (errors=25)`. All 25 errors are the same `ValueError: Missing staticfiles manifest entry for 'admin/logos/light-mode-black.png'` in admin-rendering tests (competitions admin/lifecycle/Swiss-correction workspaces and bank-catalogue admin); no assertion failures and no TFT test errors. Earlier task reports counted 20 such errors; this run counts 25 ERROR entries, including subtests reported separately, all with the same cause. `--parallel` is unusable here: the migration tests error under the parallel runner.
- `uv run ruff check .`: All checks passed.
- `pnpm check`: 0 errors, 0 warnings (6209 files).
- `pnpm vitest run`: 46 files, 383 tests passed. A first run overlapping the backend suite reported 27 browser-mode failures (dynamic-import fetch failures under load); the rerun on an idle machine passed.
- `pnpm lint`: fails with Prettier warnings in 92 files (pre-existing on main); not reformatted.

## Known limits

- **Manual lobby assignment** is deferred. Lobbies are placed from a saved random seed order, snake or stacked.
- **Split advancement** (taking different Top-N counts from different lobbies of one overall pool) is deferred; advancement is overall Top-N or per-lobby Top-N.
- Waitlist and replacement of a vacated seat is outside this slice; a vacated seat is played short, or one targeted move is offered.
- The organizer interface is English; organizer Vietnamese is future work.
- Roughly 20 to 25 admin tests error in this checkout with `Missing staticfiles manifest entry` (25 in the run above) because the static manifest is not collected. This is pre-existing and unrelated to TFT. Run `collectstatic` for a clean admin test run.
- `pnpm lint` fails on pre-existing Prettier warnings (92 files on main, including files this slice did not touch); the TFT files added or changed by this slice were formatted individually and are clean.
- SQLite runs skip locking races; use PostgreSQL for concurrency proof.
