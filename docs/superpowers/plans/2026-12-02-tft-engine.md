# TFT Engine (First Slice) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Organizers can run a solo TFT tournament (lobbies, games, re-seeding, Top-N advancement, a points final) end to end in Unfold, with read-only public lobbies and standings.

**Architecture:** A new `TFT` stage format inside the `competitions` app, mirroring Swiss. Pure logic lives in `competitions/tft.py`; locked, audited commands live in `competitions/tft_commands.py`. The existing format dispatch points (`_persist_stage_draw`, `publish_draw`, `_update_stage_completion`, `validate_stage_field`, `stage_qualification`, `generate_next_stage_draw`, lifecycle projection, `PublicStageSerializer`) each get one TFT branch that calls into those two modules.

**Tech Stack:** Django 6, DRF, Django Unfold, PostgreSQL; SvelteKit 2 / Svelte 5, Paraglide i18n, Vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-02-tft-engine-design.md` (engine) and `docs/superpowers/specs/2026-12-02-tft-seeding-design.md` (seeding). Section references below use `E§` and `S§` respectively.

## Global Constraints

- Lobby count `L = ceil(N/8)`; sizes differ by ≤ 1; full lobbies take the lowest numbers (S§3).
- Generation floor 6 players per lobby; fields 9–11 and 17 and N < 6 are blocked (S§3).
- TFT field cap 1024 (`TFT_MAX_ENTRANTS = 1024`); bracket formats keep `MAX_ENTRANTS = 256` (E§6).
- Recorded placement = in-game placement + (8 − k), k = placements entered for that game; never stored (E§7).
- Standings are computed over the stage's points pool: this stage's games, plus the previous stage's pool when `tft_carry_points` is true (S§4).
- `SIMPLE` preset: points → 1sts → top-4s → most recent pool placements backwards → current rotation seed. `RIOT` preset: points → `2×1sts + top-4s excluding 1sts` → counts of 1st, 2nd, … 8th → most recent pool placements backwards → current rotation seed (S§4).
- Defaults: points `[8,7,6,5,4,3,2,1]`, placement method `SNAKE`, re-seeding off, tiebreak preset `SIMPLE`, carry points off.
- `tft_game_count` 1–20; `tft_reseed_interval` null or 1 ≤ R < G; per-lobby `advancement_count` 1–5; `PER_LOBBY` requires re-seeding off (E§6).
- TFT divisions must be individual (`TournamentGame.is_individual`); a competition is all-TFT or has no TFT stage (E§5).
- Every mutation: `require_organizer(actor, "competitions.change_competition")`, `transaction.atomic()`, `_lock_competition`, `_check_revision`, `_record_change` with a `ChangeSet`.
- Published rotations are never reshuffled; seats are vacated (`vacated_at`), never deleted (S§7, S§8).
- Drafts, superseded rotations, actors, and internal reasons never appear in public API output.
- Organizer UI copy is English; public TFT copy exists in both `web/messages/en.json` and `web/messages/vi.json`.
- Random seeds use `secrets.SystemRandom()`.
- Run backend tests with `cd server && uv run python manage.py test competitions.tests.<module>`; web unit tests with `cd web && pnpm vitest run <path>`.

## Review Focus

1. A player withdraws after rotation publication, then the organizer records the next game for that lobby — entry must accept exactly the remaining active seats and shift placements (k = 7 → 2–8). Test pinned in Task 8.
2. A correction to a game in rotation 1 after rotation 2 is published but unplayed — rotation 2 must be superseded and regenerated, never edited in place; with any game of rotation 2 recorded it must stay. Test pinned in Task 9.
3. Two players tied on every stat across all games, one in a 7-player lobby — tiebreak falls through to current rotation seed deterministically. Test pinned in Task 1.
4. Organizer double-submits the same game (two tabs) — second submit fails on revision, not a duplicate placement. Test pinned in Task 5.
5. A 1024-player stage renders publicly without one query per lobby or seat. Test pinned in Task 11.

---

### Task 1: Pure TFT logic (`tft.py`)

**Files:**
- Create: `server/competitions/tft.py`
- Test: `server/competitions/tests/test_tft.py`

**Interfaces:**
- Produces:
  - `class TftFieldError(ValueError)`
  - `TFT_MAX_ENTRANTS = 1024`
  - `lobby_sizes(n: int) -> list[int]` — raises `TftFieldError` for `n < 6`, `n > 1024`, or any field producing a lobby under 6.
  - `place_seeds(seed_order: Sequence[int], method: str) -> list[list[int]]` — `method` is `"SNAKE"` or `"STACKED"`; returns lobbies (index 0 = lobby 1) of ids in seat order.
  - `recorded_placement(in_game: int, seated: int) -> int`
  - `@dataclass(frozen=True) class TftPlacement: stage_sequence: int; game_number: int; entry_id: int; recorded: int; points: int; carried: bool`. Points are resolved by the caller from the owning stage's table; `carried` is true for games from an earlier stage in the pool.
  - `@dataclass(frozen=True) class TftStanding: entry_id: int; rank: int; points: int; carried_points: int; firsts: int; top_fours: int; placement_counts: tuple[int, ...]; placements: tuple[int | None, ...]`. `placement_counts` has 8 items, index 0 = 1sts. `placements` lists pool games in `(stage_sequence, game_number)` order.
  - `pool_games: Sequence[tuple[int, int]]` — the ordered `(stage_sequence, game_number)` keys of every game in the pool, including unplayed ones, so all entrants have equal-length `placements`.
  - `rank_tft(entry_seeds: Mapping[int, int], placements: Iterable[TftPlacement], pool_games: Sequence[tuple[int, int]], *, preset: str) -> list[TftStanding]` — `preset` is `"SIMPLE"` or `"RIOT"`.
  - `standings_fingerprint(standings: Sequence[TftStanding]) -> str` (sha256 hex of rank order + stats)
  - `overall_qualifiers(standings: Sequence[TftStanding], count: int, eligible: Container[int]) -> list[int]`
  - `lobby_qualifiers(standings: Sequence[TftStanding], lobbies: Sequence[Sequence[int]], count: int, eligible: Container[int]) -> list[int]` — handoff order (E§10): all lobby rank 1s by standing, then rank 2s, …
  - `targeted_move(lobbies: Mapping[int, Sequence[tuple[int, int]]]) -> tuple[int, int, int] | None` — input lobby number → active `(entry_id, rotation_seed)`; returns `(entry_id, from_lobby, to_lobby)`.

- [ ] **Step 1: Write failing tests** (`SimpleTestCase`)

```python
def test_lobby_sizes_examples(self):
    self.assertEqual(lobby_sizes(30), [8, 8, 7, 7])
    self.assertEqual(lobby_sizes(8), [8])
    self.assertEqual(lobby_sizes(6), [6])
    self.assertEqual(lobby_sizes(12), [6, 6])
    self.assertEqual(lobby_sizes(1024), [8] * 128)

def test_lobby_sizes_blocked_fields(self):
    for n in (0, 5, 9, 10, 11, 17, 1025):
        with self.assertRaises(TftFieldError):
            lobby_sizes(n)

def test_lobby_sizes_invariants_6_to_1024(self):
    for n in range(6, 1025):
        if n in (9, 10, 11, 17):
            continue
        sizes = lobby_sizes(n)
        self.assertEqual((sum(sizes), len(sizes)), (n, -(-n // 8)))
        self.assertLessEqual(max(sizes) - min(sizes), 1)
        self.assertGreaterEqual(min(sizes), 6)
        self.assertEqual(sizes, sorted(sizes, reverse=True))

def test_snake_30_golden(self):
    lobbies = place_seeds(list(range(1, 31)), "SNAKE")
    self.assertEqual(lobbies[0], [1, 8, 9, 16, 17, 24, 25, 30])
    self.assertEqual(lobbies[1], [2, 7, 10, 15, 18, 23, 26, 29])
    self.assertEqual(lobbies[2], [3, 6, 11, 14, 19, 22, 27])
    self.assertEqual(lobbies[3], [4, 5, 12, 13, 20, 21, 28])

def test_stacked_30_golden(self):
    self.assertEqual(
        place_seeds(list(range(1, 31)), "STACKED"),
        [list(range(1, 9)), list(range(9, 17)), list(range(17, 24)), list(range(24, 31))],
    )

def test_recorded_placement(self):
    self.assertEqual([recorded_placement(p, 7) for p in (1, 7)], [2, 8])
    self.assertEqual([recorded_placement(p, 6) for p in (1, 6)], [3, 8])
    with self.assertRaises(ValueError):
        recorded_placement(8, 7)

def test_rank_tiebreak_order_simple(self):
    # points → firsts → top4s → most recent game → seed; see S§4
    ...  # one case per key, each pair equal on every earlier key

def test_rank_tiebreak_order_riot(self):
    # points → 2×1sts + other top-4s → placement counts → most recent → seed
    ...  # one case per key, each pair equal on every earlier key

def test_presets_disagree(self):
    # Default table, 3 games. A: (1, 5, 6) = 8+4+3 = 15 pts, RIOT score 2×1 + 0 = 2.
    # B: (4, 4, 4) = 15 pts, RIOT score 0 + 3 = 3. SIMPLE ranks A first (more 1sts); RIOT ranks B first.
    ...

def test_carried_points_in_pool(self):
    # two-stage pool: carried placements count toward points, counts, and recency;
    # carried_points equals the sum of carried placements' points
    ...

def test_short_lobby_player_tie_falls_to_seed(self):
    # Review Focus 3: identical recorded placements, one only in 7-player lobbies
    ...

def test_lobby_qualifiers_order_and_ineligible_skip(self):
    ...  # 2 lobbies, count 2, a withdrawn rank-1 is skipped; order = [L1#1, L2#1, L1#2, L2#2]

def test_targeted_move(self):
    self.assertEqual(targeted_move({1: [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (6, 6), (7, 7)],
                                    2: [(8, 8), (9, 9), (10, 10), (11, 11), (12, 12)]}),
                     (7, 1, 2))
    self.assertIsNone(targeted_move({1: [(i, i) for i in range(1, 7)],
                                     2: [(i, i) for i in range(7, 12)]}))  # largest only 6
    self.assertIsNone(targeted_move({1: [(i, i) for i in range(1, 9)]}))  # nobody short
```

The `...` bodies are the implementer's to fill with the stated cases; each must assert the exact `rank` order.

- [ ] **Step 2: Run** `uv run python manage.py test competitions.tests.test_tft` — Expected: ImportError.
- [ ] **Step 3: Implement `tft.py`.** Snake algorithm (S§5):

```python
def place_seeds(seed_order, method):
    sizes = lobby_sizes(len(seed_order))
    lobbies = [[] for _ in sizes]
    if method == "STACKED":
        it = iter(seed_order)
        return [[next(it) for _ in range(s)] for s in sizes]
    forward = True
    pending = list(seed_order)
    while pending:
        row = range(len(sizes)) if forward else range(len(sizes) - 1, -1, -1)
        for i in row:
            if pending and len(lobbies[i]) < sizes[i]:
                lobbies[i].append(pending.pop(0))
        forward = not forward
    return lobbies
```

`rank_tft` sort key per entry, where `recent = [p or 9 for p in reversed(placements)]`:
- `SIMPLE`: `(-points, -firsts, -top_fours, *recent, seed)`.
- `RIOT`: `(-points, -(2 * firsts + (top_fours - firsts)), *[-c for c in placement_counts], *recent, seed)`. Ties on the full key are impossible because seeds are unique. `targeted_move`: the short lobby is the lowest-numbered lobby with < 6 seats. The largest is the lobby with the most seats, ties broken by lowest number. Return `None` unless the largest has ≥ 7. The mover is the highest seed number in the largest lobby.
- [ ] **Step 4: Run tests** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): add lobby sizing, placement, and standings logic`

---

### Task 2: Models and migration

**Files:**
- Modify: `server/competitions/models.py` (`Stage`, new models after `StageEntry`)
- Create: `server/competitions/migrations/0007_tft.py` (via `makemigrations`)
- Test: `server/competitions/tests/test_tft_models.py`

**Interfaces:**
- Produces:
  - `Stage.Format.TFT = "TFT"`; `Stage.TftPlacementMethod` (`SNAKE`, `STACKED`); `Stage.TftAdvancementMode` (`OVERALL`, `PER_LOBBY`)
  - `Stage` fields: `tft_game_count` (PositiveSmallInteger, null), `tft_reseed_interval` (null), `tft_placement_method` (CharField blank default ""), `tft_points` (JSONField null), `tft_advancement_mode` (CharField blank default ""), `tft_tiebreak_preset` (CharField blank default ""; choices `Stage.TftTiebreakPreset` = `SIMPLE`, `RIOT`), `tft_carry_points` (BooleanField default False)
  - `LobbyRotation(draw FK related_name="rotations", number, first_game, last_game, version, state ∈ DRAFT/PUBLISHED/SUPERSEDED, placement_method, source_fingerprint, created_at, published_at)`
  - `Lobby(rotation FK related_name="lobbies", number, size_at_generation)`
  - `LobbySeat(lobby FK related_name="seats", entry FK StageEntry related_name="lobby_seats", rotation FK (denormalised for constraints), seed, vacated_at null, moved_from FK self null)`
  - `LobbyGame(lobby FK related_name="games", number, recorded_at null)`
  - `GamePlacement(game FK related_name="placements", seat FK LobbySeat, in_game_placement)`

- [ ] **Step 1: Write failing tests**

Tests: `test_tft_fields_rejected_on_other_formats` (IntegrityError on a SWISS_FIXED stage with `tft_game_count=3`); `test_tft_game_count_range` (0 and 21 rejected); `test_reseed_interval_below_game_count`; `test_per_lobby_requires_no_reseed`; `test_per_lobby_count_1_to_5`; `test_one_current_rotation_per_number` (two non-SUPERSEDED rotations with the same (draw, number) rejected); `test_unique_active_seat_per_rotation_entry` (two seats with `vacated_at` null for the same entry rejected; a vacated one plus an active one allowed); `test_unique_rotation_seed`; `test_unique_game_placement`.

- [ ] **Step 2: Run** `uv run python manage.py test competitions.tests.test_tft_models` — Expected: FAIL.
- [ ] **Step 3: Implement.** Constraints (all `CheckConstraint`/`UniqueConstraint` with `condition=`):
  - `stage_tft_fields_only_tft`: TFT fields null/blank unless `format="TFT"`; when `format="TFT"`, `tft_game_count` 1–20, `tft_placement_method` in choices, `tft_points` not null.
  - `stage_tft_reseed`: `tft_reseed_interval` null or `1 ≤ R < tft_game_count`.
  - `stage_tft_per_lobby`: `PER_LOBBY` ⇒ `tft_reseed_interval` null and `1 ≤ advancement_count ≤ 5`.
  - `stage_tft_preset_and_carry`: `format="TFT"` ⇒ `tft_tiebreak_preset` in (`SIMPLE`, `RIOT`); otherwise it is `""` and `tft_carry_points` is false; `tft_carry_points` ⇒ `sequence ≥ 2`.
  - Extend `stage_valid_advancement` with `Q(format="TFT", advancement_count__gte=1, advancement_count__lte=1024)`.
  - Partial unique: rotation `(draw, number)` where state ≠ SUPERSEDED; seat `(rotation, entry)` where `vacated_at` null; seat `(rotation, seed)` where `vacated_at` null; game `(lobby, number)`; placement `(game, seat)` and `(game, in_game_placement)`; `in_game_placement` 1–8; `size_at_generation` 6–8.
  - Points-table shape (8 non-negative non-increasing ints) is validated in Task 3, not the DB.
- [ ] **Step 4:** `uv run python manage.py makemigrations competitions -n tft`, then run tests and `uv run python manage.py test competitions.tests.test_migrations` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): add TFT stage fields and lobby models`

---

### Task 3: Configure TFT stages and validate the plan

**Files:**
- Create: `server/competitions/tft_commands.py`
- Modify: `server/competitions/stage_commands.py` (`validate_stage_field`, `validate_stage_plan`, `_configured_incoming_count`)
- Modify: `server/competitions/command_support.py` (import `TFT_MAX_ENTRANTS` where the field cap is checked)
- Test: `server/competitions/tests/test_tft_plan.py`

**Interfaces:**
- Consumes: `lobby_sizes`, `TftFieldError`, `TFT_MAX_ENTRANTS` (Task 1); Stage TFT fields (Task 2).
- Produces:
  - `configure_tft(*, actor, competition_id: int, expected_revision: int, stage_sequence: int = 1, name: str, game_count: int, reseed_interval: int | None, placement_method: str = "SNAKE", points: Sequence[int] = (8, 7, 6, 5, 4, 3, 2, 1), advancement_mode: str = "", advancement_count: int | None = None, tiebreak_preset: str = "SIMPLE", carry_points: bool = False) -> Stage`
  - `tft_points_warning(stage: Stage) -> str` — non-empty when a carrying stage's pool contains stages with different points tables (the admin form shows it; saving is allowed).
  - `tft_outgoing_count(stage: Stage, incoming: int | None) -> int | None` — overall: `advancement_count`; per-lobby: `ceil(incoming/8) * advancement_count`, or `None` when `incoming` is `None`.
  - `validate_stage_field` returns `(outgoing, L * G)` for TFT.

- [ ] **Step 1: Write failing tests** (use the `SwissPlanTests` fixture pattern for a competition with N selected individual entrants)

  - `test_configure_tft_saves_defaults_and_changeset` — stage fields equal the defaults; `ChangeSet.kind == "stage_configured"`.
  - `test_points_table_validation` — rejects length ≠ 8, negatives, increasing, non-int.
  - `test_team_division_rejected` — `main_roster_size=5` → `ValidationError`.
  - `test_mixing_formats_rejected` — TFT stage 1 + single-elimination stage 2 → `validate_stage_plan` raises.
  - `test_field_cap_tft_1024_bracket_256` — `validate_stage_field(tft_stage, 1024)` OK; `(tft_stage, 1025)` raises; elimination at 257 still raises.
  - `test_blocked_field_rejected` — incoming 10 raises with "lobbies of at least 6".
  - `test_per_lobby_outgoing_and_pending` — per-lobby 4 with 128 → outgoing 64; later-stage incoming unknown → `None` and `requires_actual_field_validation`.
  - `test_carry_points_rules` — rejected on stage 1; accepted on stage 2 after a TFT stage; the default preset is `SIMPLE` and `RIOT` is accepted; an unknown preset is rejected.
  - `test_points_table_mismatch_warns` — a carrying stage with `[10,8,6,4,3,2,1,0]` after an 8→1 stage → `tft_points_warning` is non-empty.
  - `test_outgoing_must_be_valid_next_field` — overall 10 into a TFT successor raises.
  - `test_final_stage_needs_no_advancement` / `test_non_final_needs_advancement_mode`.
  - `test_settings_locked_after_first_publication` — reuse `_validate_stage_sequence` lock.

- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** `configure_tft` mirrors `configure_swiss` (same lock/revision/`_validate_stage_sequence`/`_invalidate_drafts`/`_record_change` sequence). It fills the unused `series_mode="FIXED_GAMES"` and `default_series_length=game_count`, and leaves win/draw/loss and `tiebreaks` at their defaults. `validate_stage_field` gains a TFT branch that checks `6 ≤ n ≤ TFT_MAX_ENTRANTS` and `lobby_sizes(n)` (mapping `TftFieldError` → `ValidationError`) before the 256 check, and returns `count = len(sizes) * tft_game_count`. `validate_stage_plan` rejects mixed TFT/non-TFT plans and non-individual divisions, and validates each TFT outgoing count with `lobby_sizes` when not final. `_configured_incoming_count` uses `tft_outgoing_count`.
- [ ] **Step 4: Run** this module plus `competitions.tests.test_stage_plan competitions.tests.test_swiss_plan` — Expected: PASS (no regression).
- [ ] **Step 5: Commit** `feat(tft): configure TFT stages and validate plans`

---

### Task 4: First-stage draw, rotation 1, publication

**Files:**
- Modify: `server/competitions/tft_commands.py`
- Modify: `server/competitions/command_support.py` (`_persist_stage_draw` dispatch; skip Swiss limit for TFT)
- Modify: `server/competitions/commands.py` (`publish_draw` TFT branch)
- Test: `server/competitions/tests/test_tft_commands.py`

**Interfaces:**
- Consumes: `place_seeds`, `lobby_sizes` (Task 1), `configure_tft` (Task 3).
- Produces:
  - `save_tft_draw(*, actor, competition_id: int, expected_revision: int, stage_id: int | None = None) -> StageDraw` — first stage only, always random.
  - `_persist_tft_fixtures(draw: StageDraw, entries: Sequence[StageEntry]) -> LobbyRotation` — builds rotation 1 (DRAFT) using `stage.tft_placement_method` over entries in seed order; creates `Lobby`, `LobbySeat` (seed = position in seed order), and one `LobbyGame` per game number in `1..last_game` where `last_game = tft_reseed_interval or tft_game_count`.
  - `_tft_rotation_payload(rotation: LobbyRotation) -> dict` — `{"rotation_id", "number", "first_game", "last_game", "lobbies": [{"number", "entrant_ids": [...]}]}`.

- [ ] **Step 1: Write failing tests**

  - `test_save_draw_random_and_rotation_1_draft` — 30 entrants: draw `randomized=True`, rotation `(number, state, first_game, last_game) == (1, "DRAFT", 1, R or G)`, lobby sizes `[8,8,7,7]`, `LobbyGame` count `4 * last_game`.
  - `test_save_draw_rejects_blocked_field` — 10 entrants → `ValidationError`.
  - `test_publish_publishes_rotation` — after `commands.publish_draw`: draw and rotation 1 `PUBLISHED` with `published_at`; stage `READY`; ChangeSet `public_data` has no entrant private data beyond the existing pattern.
  - `test_publish_rejects_team_division`.

- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** In `_persist_stage_draw`, add `elif stage.format == Stage.Format.TFT: _persist_tft_fixtures(draw, entries)`. In `publish_draw`, before the match-count check, add a TFT branch that requires exactly one DRAFT rotation 1 and publishes it with the same `now`. Skip the `match_count`/`slot_count`/`_validate_saved_draw` checks for TFT. Add the rotation payload to `public_data`.
- [ ] **Step 4: Run** this module plus `competitions.tests.test_commands` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): save random first-stage draws and publish rotation 1`

---

### Task 5: Recording games, standings, completion, champion

**Files:**
- Modify: `server/competitions/tft_commands.py`
- Modify: `server/competitions/commands.py` (`_update_stage_completion` dispatch)
- Modify: `server/competitions/lifecycle_commands.py` (`_ending_candidates` TFT branch: candidate = first eligible standing)
- Test: `server/competitions/tests/test_tft_games.py`

**Interfaces:**
- Consumes: `recorded_placement`, `rank_tft`, `TftPlacement` (Task 1).
- Produces:
  - `record_tft_game(*, actor, game_id: int, expected_revision: int, placements: Mapping[int, int]) -> LobbyGame` — `placements` maps `LobbySeat.pk` → in-game placement.
  - `tft_pool_draws(draw: StageDraw) -> list[StageDraw]` — the current published draws of the pool, earliest stage first: this draw, preceded by its `source_draw`'s pool while `stage.tft_carry_points` is true.
  - `tft_placements(draw: StageDraw, *, overrides: Mapping[int, Mapping[int, int]] | None = None) -> tuple[list[TftPlacement], list[tuple[int, int]]]` — placements and `pool_games` over `tft_pool_draws(draw)`, limited to entrants in `draw`. Points come from each game's own stage table. `overrides` maps game id → seat id → in-game placement (used by corrections, Task 9).
  - `tft_standings(draw: StageDraw, *, overrides=None) -> list[TftStanding]` — uses `draw.stage.tft_tiebreak_preset`; seeds from each entry's active seat in the latest PUBLISHED rotation of `draw`.
  - `update_tft_completion(draw: StageDraw) -> None`

- [ ] **Step 1: Write failing tests**

  - `test_record_shifts_short_lobby` — 7-player lobby, in-game 1 → standing `placements[0] == 2`, points 7 with default table.
  - `test_rejects_wrong_seat_set_duplicate_and_gap` — missing seat, vacated seat included, duplicate placement, placement 8 in a 7-seat game → each `ValidationError`.
  - `test_rejects_out_of_order_game` — recording game 2 before game 1 in the same lobby fails.
  - `test_rejects_draft_rotation_game`.
  - `test_double_submit_fails_on_revision` — Review Focus 4: second call with the stale revision raises and leaves one set of placements.
  - `test_custom_points_table` — `[10,8,6,4,3,2,1,0]` totals.
  - `test_carried_standings` — stage 2 with `tft_carry_points=True`: every entrant's `carried_points` equals their stage-1 total, and `points` = carried + stage 2. A non-qualifier from stage 1 is absent.
  - `test_stage_in_progress_then_complete_with_champion` — final stage, all games recorded → `COMPLETE`, `champion` = rank 1 entrant; non-final stage → status awaits advancement (`stage_qualification` from Task 7 can be stubbed by only asserting `COMPLETE` is not set until Task 7 lands; Task 7 adds the qualification assertion).
  - `test_withdrawn_leader_not_champion` — rank-1 entrant `WITHDRAWN` → champion is rank 2.
  - `test_competition_end_offers_standings_leader` — `preview_competition_end` on a partly played final TFT stage offers the current first eligible standing; `apply_competition_end` then `preview_competition_reopen` round-trips as for other formats.

- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** `record_tft_game` locks the competition via the game's `lobby.rotation.draw.stage.competition_id` and requires the rotation to be `PUBLISHED`, the game unrecorded, and the previous game number in this lobby recorded. The seat keys must equal the lobby's active seats, and the values must be a permutation of `1..k`. It creates `GamePlacement`s, sets `recorded_at`, calls `_update_stage_completion(draw)`, and records ChangeSet kind `"tft_game_recorded"` with public data `{lobby_number, game_number, placements: [{entrant_id, recorded}]}`. `update_tft_completion` sets `IN_PROGRESS` once any game is recorded. When every `LobbyGame` of a full stage (`last_game == tft_game_count` across published rotations) is recorded: a final stage is `COMPLETE` with `champion` = first eligible standing (eligible = entrant `ACTIVE`); a non-final stage defers to Task 7's qualification.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): record game placements and compute standings`

---

### Task 6: Re-seeding rotations

**Files:**
- Modify: `server/competitions/tft_commands.py`
- Test: `server/competitions/tests/test_tft_rotations.py`

**Interfaces:**
- Consumes: `tft_standings`, `standings_fingerprint`, `place_seeds` (Tasks 1, 5).
- Produces:
  - `generate_tft_rotation(*, actor, stage_id: int, expected_revision: int) -> LobbyRotation` — DRAFT rotation k+1; replaces an existing DRAFT k+1 (supersedes it).
  - `publish_tft_rotation(*, actor, rotation_id: int, expected_revision: int) -> LobbyRotation`
  - `_build_rotation(draw, number: int, seed_order: list[int], fingerprint: str) -> LobbyRotation` (shared with Task 9).

- [ ] **Step 1: Write failing tests**

  - `test_cannot_generate_before_rotation_complete`.
  - `test_reseed_uses_current_standings_snake` — 16 players, R=2, G=4: rotation 2 seeds = standing order; lobby 1 = standings 1,4,5,8,9,12,13,16.
  - `test_reseed_excludes_withdrawn_and_resizes` — 17 active minus 1 withdrawn → `[8, 8]`.
  - `test_reseed_blocked_field` — withdrawals leave 10 → `ValidationError` naming the floor.
  - `test_last_rotation_shorter` — G=5, R=2 → rotation 3 covers game 5 only.
  - `test_publish_rotation_requires_draft_and_fingerprint_match` — record nothing in between; a stale fingerprint (simulate by editing a placement row directly) refuses publish with "regenerate".
  - `test_no_reseed_when_interval_null`.

- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** using the same lock/revision/ChangeSet pattern. ChangeSet kinds: `"tft_rotation_saved"` (private payload) and `"tft_rotation_published"` (public payload via `_tft_rotation_payload`).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): re-seed rotations from current standings`

---

### Task 7: Qualification and handoff

**Files:**
- Modify: `server/competitions/tft_commands.py`
- Modify: `server/competitions/qualification.py` (`stage_qualification` TFT branch)
- Modify: `server/competitions/handoff_commands.py` (`_source_field` expected count; `generate_next_stage_draw` ordering)
- Test: `server/competitions/tests/test_tft_handoffs.py`

**Interfaces:**
- Consumes: `overall_qualifiers`, `lobby_qualifiers` (Task 1); `tft_standings` (Task 5); `tft_outgoing_count` (Task 3).
- Produces:
  - `tft_qualification(draw: StageDraw, *, entrant_statuses: Mapping[int, str] | None = None, overrides=None) -> dict` — same keys as `stage_qualification` returns today (`qualification_state` ∈ `PENDING`/`RESOLVED`, `qualifier_entry_ids` **in handoff order**, `fingerprint`, `block_reason`, `resolution_states={}`).
  - `stage_qualification(draw, ...)` returns `tft_qualification(...)` for TFT stages.

- [ ] **Step 1: Write failing tests**

  - `test_overall_top_n` and `test_per_lobby_top_n` (including a withdrawn entrant inside the cutoff replaced by the next eligible).
  - `test_qualification_pending_until_all_games`.
  - `test_handoff_keeps_rank_order` — `generate_next_stage_draw` for a TFT destination: `StageEntry.seed` order equals `qualifier_entry_ids` order (no shuffle), and bracket-format handoff still shuffles (existing test untouched).
  - `test_three_stage_handoff` — per-lobby → overall → final: seeds and lobby membership match the golden expectations from S§5.
  - `test_crown_shaped_chain` — 40 players: stage 1 (6 games, R=2, overall Top 32), then stages of 2, 2 and 2 games cutting to 24, 16 and 8, each with `RIOT` and `tft_carry_points=True`, then a final stage of 8. With scripted placements, each cut and the finals field match a hand-computed table, and carried totals rank the handoffs.
  - `test_fingerprint_changes_on_correction_input` — `overrides` changes `fingerprint`.
  - Extend Task 5's non-final completion test: all games recorded → stage `AWAITING` until handoff confirmation, as today.

- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** In `generate_next_stage_draw`: `order = [e.entrant_id for e in entries]` sorted by `snapshot["qualifier_entry_ids"].index(e.pk)` when `stage.format == Stage.Format.TFT`, else the existing shuffle. Pass `randomized=False` for TFT. `_source_field` expected = `tft_outgoing_count(previous, source.entries.count())` for a TFT previous stage.
- [ ] **Step 4: Run** this module plus `competitions.tests.test_handoffs competitions.tests.test_swiss_handoffs competitions.tests.test_qualification` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): qualify Top-N overall or per lobby and seed handoffs by rank`

---

### Task 8: No-shows, withdrawals, targeted move

**Files:**
- Modify: `server/competitions/lifecycle_commands.py` (`_transition_projection`, `apply_entrant_transition` TFT branch)
- Modify: `server/competitions/tft_commands.py`
- Test: `server/competitions/tests/test_tft_lifecycle.py`

**Interfaces:**
- Consumes: `targeted_move` (Task 1); `record_tft_game` (Task 5).
- Produces:
  - `vacate_tft_seats(entrant: CompetitionEntrant, now: datetime) -> list[int]` — vacated seat ids in the current published or draft rotation whose lobby has unrecorded games.
  - `preview_tft_move(*, actor, lobby_id: int, expected_revision: int) -> dict | None` — `{"entrant_id", "from_lobby", "to_lobby", "seed"}` or `None`.
  - `apply_tft_move(*, actor, lobby_id: int, expected_revision: int, internal_reason: str = "") -> LobbySeat` — vacates the old seat and creates a new seat in the short lobby with `moved_from` set, same rotation seed. Fails if the short lobby has started its next game (any game with `number >` the last recorded number already recorded) or if the preview no longer matches.

- [ ] **Step 1: Write failing tests**

  - `test_withdraw_after_publish_vacates_seat_only` — Review Focus 1: other lobbies untouched; rotation `source_fingerprint` unchanged; the next game accepts 7 seats and records 2–8.
  - `test_recorded_placements_survive_withdrawal`.
  - `test_restore_does_not_reseat_published_rotation` — restored entrant appears in the next generated rotation.
  - `test_move_offered_only_when_largest_has_7` — two lobbies 6→5 and 7 → move offered; 5 and 6 → `None`.
  - `test_move_applies_once_and_records_changeset` — ChangeSet kind `"tft_seat_moved"`; seat history kept (old seat `vacated_at` set).
  - `test_declined_move_plays_short` — no call to apply; the 5-player game records 4–8.
  - `test_move_refused_after_short_lobby_next_game_started`.

- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** In `_transition_projection`, TFT stages contribute `"tft_seat_impacts": [{lobby_number, rotation_number}]` instead of match impacts. `apply_entrant_transition` calls `vacate_tft_seats` for withdraw/disqualify, then `_update_stage_completion(draw)`.
- [ ] **Step 4: Run** this module plus `competitions.tests.test_entrant_lifecycle` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): handle no-shows with vacated seats and an optional targeted move`

---

### Task 9: Corrections

**Files:**
- Modify: `server/competitions/tft_commands.py`
- Modify: `server/competitions/handoff_commands.py` (`project_handoff_corrections` accepts a TFT source)
- Test: `server/competitions/tests/test_tft_corrections.py`

**Interfaces:**
- Consumes: `tft_placements(overrides=…)`, `tft_standings`, `tft_qualification`, `_build_rotation`, `project_handoff_corrections`, `apply_handoff_impact`.
- Produces:
  - `preview_tft_correction(*, actor, game_id: int, expected_revision: int, placements: Mapping[int, int]) -> dict` — `{"token": str, "impact": {"standings_changed": [...], "superseded_rotations": [ids], "published_rotations_to_republish": [ids], "qualification_changed": bool, "champion_before", "champion_after", "handoff": <project_handoff_corrections output or None>}}`. Token signed with salt `"competitions.tft_correction"`, `max_age=3600`.
  - `review_tft_correction(*, actor, token: str) -> dict`
  - `apply_tft_correction(*, actor, token: str, internal_reason: str) -> LobbyGame`

- [ ] **Step 1: Write failing tests**

  - `test_correct_unplayed_draft_rotation_regenerated` — draft rotation 2 superseded; new draft from corrected standings.
  - `test_correct_published_unplayed_rotation_needs_confirmation` — Review Focus 2: published rotation 2 listed in `published_rotations_to_republish`; after apply it is SUPERSEDED and a new rotation 2 is PUBLISHED (republish is part of the confirmed apply).
  - `test_played_rotation_never_reshuffled` — rotation 2 with one recorded game keeps its lobbies; standings change only.
  - `test_changeset_has_before_after_and_reason` — `private_data["before"]`, `["after"]`, `internal_reason` non-empty required.
  - `test_correction_changes_champion`.
  - `test_correction_projects_saved_successor_draw`.
  - `test_correction_ripples_through_carried_chain` — correcting a stage-1 game changes stage-2 standings when stage 2 carries points. Stage 2's unplayed rotations follow the same supersede rules; its played rotations keep their lobbies.
  - `test_stale_token_rejected_after_other_change`.

- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** Mirror the `preview_correction` / `review_correction_preview` / `apply_correction` flow in `commands.py`: sign the payload, re-check the revision on apply, replace that game's `GamePlacement`s, then walk later rotations in order. A rotation with no recorded game whose fingerprint differs from the new standings at its first game is superseded and rebuilt with `_build_rotation` (same state it had). Then recompute completion and apply the handoff impact.
- [ ] **Step 4: Run** this module plus `competitions.tests.test_stage_corrections` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): correct game results with impact preview`

---

### Task 10: Organizer UI (Unfold)

**Files:**
- Modify: `server/competitions/forms.py` (`TftStageForm`, `TftGameForm`, `TftCorrectionForm`, `TftMoveForm`)
- Modify: `server/competitions/admin_workspace.py` (`tft_workspace(draw) -> dict`)
- Modify: `server/competitions/admin.py` (stage form choice, workspace context, URLs/views: `tft_rotation_generate`, `tft_rotation_publish`, `tft_game_record`, `tft_game_correct`, `tft_move`)
- Create: `server/competitions/templates/admin/competitions/tft_workspace.html` (follow the Swiss workspace template's location/naming)
- Test: `server/competitions/tests/test_tft_workspace.py`

**Interfaces:**
- Consumes: all `tft_commands` public functions.
- Produces: `tft_workspace(draw) -> {"rotations": [{"id", "number", "state", "games": (first, last), "lobbies": [{"id", "number", "seats": [{"id", "seed", "name", "vacated"}], "games": [{"id", "number", "recorded", "placements"}], "move": dict | None}]}], "standings": [...], "can_generate": bool}`

- [ ] **Step 1: Write failing tests** using the Django test client as an organizer (pattern from `test_swiss_workspace.py`):
  - TFT appears in the stage format choices only for individual divisions.
  - The stage form saves defaults and shows validation errors (points table, per-lobby + re-seed).
  - The workspace shows rotation 1 lobbies after save, and the generate/publish buttons only when valid.
  - Posting the game form records placements and shows the shifted recorded placement preview for a 7-seat lobby.
  - The correction confirm page lists impacted rotations and requires an internal reason.
  - The move button appears only under the S§7 conditions.
  - Non-organizers get 403 on every TFT view.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** following the Swiss admin views (`_swiss_round_view` pattern) and existing confirmation templates.
- [ ] **Step 4: Run** this module plus `competitions.tests.test_admin competitions.tests.test_workspace` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): add organizer lobby, game, and correction workspace`

---

### Task 11: Public API

**Files:**
- Modify: `server/competitions/serializers.py` (`PublicStageSerializer`: `tft_rules`, `tft_standings`, `tft_rotations`; `get_champion` and `get_qualification` TFT handling; `get_rounds` returns `[]` for TFT)
- Modify: `server/competitions/views.py` (`_published_stage_queryset` / `_published_competition_queryset` prefetch for published rotations → lobbies → seats → entry → entrant, games → placements)
- Test: `server/competitions/tests/test_tft_api.py`

**Interfaces:**
- Produces (JSON):
  - `tft_rules`: `{"game_count", "reseed_interval", "placement_method", "points": [8 ints], "advancement_mode", "advancement_count", "tiebreak_preset", "carry_points"}` or `null`
  - `tft_standings`: `[{"rank", "entry": PublicEntry, "points", "carried_points", "firsts", "top_fours", "placements": [int|null], "status": "QUALIFIED"|"ELIMINATED"|"WITHDRAWN"|"DISQUALIFIED"|"ACTIVE"}]`
  - `tft_rotations`: `[{"number", "first_game", "last_game", "lobbies": [{"number", "size", "missing_top": int, "seats": [{"seed", "entry": PublicEntry, "vacated": bool, "standing": int}], "games": [{"number", "recorded": bool, "placements": [{"entry_id", "recorded", "points"}]}]}]}]` — PUBLISHED rotations only.

- [ ] **Step 1: Write failing tests**
  - Shape of all three fields for a published, partly played stage.
  - Draft rotations and superseded rotations are absent.
  - No actor or internal reason keys anywhere in the payload (recursive key scan).
  - `test_1024_player_stage_query_count` — Review Focus 5: `assertNumQueries(<constant>)` for GET on the stage with 128 lobbies × 2 recorded games. The constant is measured once and must not depend on lobby count. Assert the same count at 64 lobbies.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** using prefetches plus one `tft_standings(draw)` call per stage. Pass standings into lobby seat rows via serializer context, so seats don't each trigger a query.
- [ ] **Step 4: Run** this module plus `competitions.tests.test_api competitions.tests.test_swiss_api` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(tft): expose published lobbies and standings in the public API`

---

### Task 12: Public SvelteKit view

**Files:**
- Modify: `web/src/lib/api/types.ts` (`PublicCompetitionTftRules`, `PublicCompetitionTftStanding`, `PublicCompetitionTftRotation`; extend the stage type and the `format` union with `'TFT'`)
- Create: `web/src/lib/components/competitions/TftStage.svelte`
- Create: `web/src/lib/components/competitions/tft-stage.svelte.spec.ts`
- Modify: `web/src/routes/tournaments/[slug]/games/[gameId]/bracket/+page.svelte` (render `<TftStage>` instead of rounds when `stage.format === 'TFT'`; handle the new ChangeSet kinds in the changes feed labels)
- Modify: `web/messages/en.json`, `web/messages/vi.json` (`bracket_tft_*` keys)
- Test: `web/src/routes/bracket-page.svelte.spec.ts` (one TFT fixture case)

**Interfaces:**
- Consumes: Task 11 JSON.
- Produces: `TftStage.svelte` props `{ stage: PublicCompetitionStage }`.

- [ ] **Step 1: Write failing component tests**
  - Standings table renders rank, name, points, 1sts, top-4s, per-game placements, and a status badge.
  - With `carry_points`, a "carried" column appears and the tiebreak preset is named under the table. Without it, there is no carried column.
  - Each lobby lists players with seed and standing; a 7-player lobby shows the "no 1st place" note (`missing_top=1`) and a 6-player lobby shows "no 1st or 2nd".
  - A vacated seat renders as withdrawn and is not dropped.
  - The champion and qualifiers are shown when present.
  - Vietnamese locale renders the `vi` strings.
  - The bracket page with a TFT stage renders `TftStage` and no bracket rounds.
- [ ] **Step 2: Run** `cd web && pnpm vitest run src/lib/components/competitions src/routes/bracket-page.svelte.spec.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** with existing shadcn-svelte table/card/badge primitives from `src/lib/components/ui`. Tables use `<th scope>` headers; lobby sections use `aria-labelledby`, like the Swiss section.
- [ ] **Step 4: Run** the tests plus `pnpm check` and `pnpm lint` — Expected: PASS, 0 errors.
- [ ] **Step 5: Commit** `feat(web): show TFT lobbies and standings on the public bracket page`

---

### Task 13: End-to-end journey, operating guide, roadmap

**Files:**
- Modify: `server/e2e/serve.py` (`seed()` adds a 16-player TFT division: two TFT stages, overall Top-8 then a final)
- Create: `web/e2e/django/tft.spec.ts`
- Create: `docs/testing/competition-tft.md`
- Modify: `docs/TODO.md` §5.1 checkboxes, `docs/superpowers/specs/2026-12-02-tft-engine-design.md` and `...-tft-seeding-design.md` status lines

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Write the Playwright journey** — `tft.spec.ts`: an organizer logs in to admin, configures (seeded), publishes the draw, records all games of stage 1 with R=1 re-seeding (publishing each rotation), confirms advancement, generates and publishes the final, records the final's games, and corrects one final game with a reason. The public page then shows lobbies, standings, the champion, and the Changes entries, in both `en` and `vi`.
- [ ] **Step 2: Run** `cd web && pnpm test:e2e e2e/django/tft.spec.ts` — Expected: FAIL before the seed exists, PASS after.
- [ ] **Step 3: Write `docs/testing/competition-tft.md`** following `competition-swiss.md`: how to seed, operate, and correct; the commands run and their results; known limits (Checkmate and manual lobby assignment deferred).
- [ ] **Step 4: Run the full suites** — `cd server && uv run python manage.py test && uv run ruff check .` and `cd web && pnpm check && pnpm lint && pnpm test` — Expected: all PASS.
- [ ] **Step 5: Commit** `test(tft): add end-to-end journey and operating guide`
