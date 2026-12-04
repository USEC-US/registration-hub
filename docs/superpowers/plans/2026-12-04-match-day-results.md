# Match-Day Results Table Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Results tab in the competition workspace where each head-to-head match or TFT lobby game is recorded in place, saved on Enter, without leaving the page.

**Architecture:** A new module `competitions/admin_results.py` builds the tab's rows and wraps the existing commands (`finalize_match`, `record_tft_game`) with a "what the row showed is still true" guard instead of the page's revision. Two POST views on `CompetitionAdmin` return HTML fragments that htmx (already loaded by Unfold's skeleton) swaps into the page: the saved row in place, plus newly ready rows out-of-band.

**Tech Stack:** Django 6, django-unfold 0.102 (htmx from `unfold/js/htmx/htmx.js`), the workspace's own `competitions/workspace.css`, pytest with Django `TestCase`.

**Spec:** `docs/superpowers/specs/2026-12-04-match-day-results-design.md`

## Global Constraints

- `finalize_match` and `record_tft_game` remain the only way results are written. No direct model writes from the table.
- Rows already on the page are never re-rendered by another row's save (typed values must survive).
- A save never fails only because a different row was saved; it fails when what this row showed (pairing, series rule, seated players) changed, or when the match/game was already recorded.
- Head-to-head editing needs `competitions.change_match`; TFT editing needs `competitions.change_competition`. The tab shows to users who can view matches. Nothing is editable after the competition ends. Save views re-check permissions.
- Laptop only. No phone layout.
- Styling uses the workspace's `cw-` classes in `server/competitions/static/competitions/workspace.css` (not Unfold Tailwind).
- Tests: `cd server && uv run pytest`, written first. Commits GPG-signed, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Organizer typed scores in row B, then saved row A** → row B's inputs are untouched (the response must not contain row B, and the swap target is only row A plus append-only containers). Pinned in Task 3 `test_save_response_contains_only_saved_row_and_new_rows`.
2. **A correction elsewhere changed the pairing of a row on screen** → the save is refused with the new pairing named, typed scores kept. Pinned in Task 3 `test_changed_pairing_is_refused_and_keeps_scores`.
3. **Two organizers: the revision moved between the guard and the command** → the view retries once and succeeds. Pinned in Task 3 `test_revision_race_is_retried_once`.
4. **TFT lobby had a player moved in after the page loaded** → refused with "Players in this lobby changed", block re-rendered with current seats. Pinned in Task 4 `test_changed_seats_are_refused`.
5. **A viewer without the edit permission POSTs directly to a save URL** → 403, nothing recorded. Pinned in Task 3 and Task 4 permission tests.

---

### Task 1: Rows for the Results tab

**Files:**
- Modify: `server/competitions/admin_workspace.py` (extract `recordable` from `match_card`)
- Create: `server/competitions/admin_results.py`
- Test: `server/competitions/tests/test_results_tab.py`

**Interfaces:**
- Produces, in `admin_workspace.py`:
  - `recordable(match: Match) -> bool`: the draw and round are published, the match is not historical (same test as `match_card` today), both slots resolved to an entry, status Pending or Live. `match_card` uses it for its "Enter result" branch; its behaviour does not change.
- Produces, in `admin_results.py` (rows are dicts, like `match_card`):
  - `ready_match_ids(draw: StageDraw) -> set[int]`
  - `match_rows(draw: StageDraw, user, *, only: set[int] | None = None) -> list[dict]`: one dict per recordable match, ordered by round section, round number, match number. Keys: `id`, `code`, `round_label`, `group_name` (or `None`), `series_label`, `series_length`, `sides` (two dicts: `position`, `label`, `entry_id`), `editable` (`user.has_perm("competitions.change_match")` and competition not ended), `save_url` (reverse of `admin:competitions_results_match_save`, Task 3; `None` when not editable).
  - `ready_game_ids(draw: StageDraw) -> set[int]`: for each lobby of the current published rotation of a published draw, the earliest unrecorded game, when the previous game in that lobby is recorded (or it is the rotation's first game) and `tft_checkmate(draw)` is falsy. Must equal the games `tft_workspace` gives a `record_url`.
  - `tft_blocks(draw: StageDraw, user, *, only: set[int] | None = None) -> list[dict]`: one per ready game. Keys: `game_id`, `lobby_number`, `game_number`, `seats` (list of `{id, seed, name}`, active seats by seed), `seat_ids` (comma-joined string), `shift` (`8 - len(seats)`), `editable` (`change_competition` and not ended), `save_url` (`admin:competitions_results_tft_save`, Task 4).
  - `recorded_rows(draw: StageDraw, user) -> list[dict]`: Final matches (excluding Bye and Empty outcomes) and recorded TFT games of this draw, newest first (`completed_at` / `recorded_at`). Keys: `kind` (`"match"`/`"tft"`), `label` (match: `match_card` title and scores, using `"W"/"FF"` for forfeit and "Double forfeit"; TFT: "Lobby N · Game M" and placements by recorded place), `correct_url` (match: `match_card`'s `result_url` when its `result_label` is "Correct result"; TFT: `admin:competitions_tft_game_correct` under the same condition `tft_workspace` uses for `correct_url`), `at`.
  - `results_context(competition, stage, draw, user) -> dict` with keys `result_matches`, `result_lobbies`, `result_recorded`, `results_note`. `results_note` is `None` when anything is ready, otherwise "Checkmate decided this stage." when `tft_checkmate(draw)`, else "No results are waiting. The next step is on the Bracket & matches tab."

- [ ] **Step 1: Write the failing tests** in `test_results_tab.py`, class `ResultsRowsTests(TestCase)`, reusing `CompetitionWorkspaceTests.setUpTestData` and `_draft` from `test_workspace.py` (same pattern `test_tft_workspace.py` uses to borrow helpers), plus a `ResultsTftRowsTests` class borrowing the helpers `TftWorkspaceTests` borrows.

```python
def test_only_recordable_matches_are_rows(self):
    competition, draw = self._draft(published=True)
    pending = Match.objects.get(round__draw=draw, round__number=1, status=Match.Status.PENDING)
    rows = match_rows(draw, self.organizer)
    self.assertEqual([row["id"] for row in rows], [pending.pk])  # the bye and the waiting final are not rows
    self.assertTrue(rows[0]["editable"])
    self.assertEqual(rows[0]["series_label"], "Best of 3")

def test_unpublished_draw_has_no_rows(self):
    _, draw = self._draft()
    self.assertEqual(match_rows(draw, self.organizer), [])

def test_viewer_rows_are_read_only(self):
    competition, draw = self._draft(published=True)
    self.viewer.user_permissions.set(Permission.objects.filter(codename="view_match"))
    row = match_rows(draw, self.viewer)[0]
    self.assertFalse(row["editable"])
    self.assertIsNone(row["save_url"])

def test_recorded_rows_are_newest_first_with_correction_link(self):
    # finalize the round-1 match, then the final; recorded_rows lists the final first,
    # each with correct_url == reverse("admin:competitions_match_correct_detail", args=[pk])

def test_group_stage_lists_every_group_with_its_name(self):
    # fixtures.HandoffTests._chain(source_format="ROUND_ROBIN", ...) from test_handoffs;
    # rows include matches from more than one group, each with group_name set

def test_ready_games_match_tft_workspace_record_links(self):
    draw = self._published(16)
    self._record(self._game(draw, 1, lobby=1))
    expected = {g["id"] for r in tft_workspace(draw, actor=self.actor)["rotations"]
                for lobby in r["lobbies"] for g in lobby["games"] if g["record_url"]}
    self.assertEqual(ready_game_ids(draw), expected)
    self.assertEqual({b["lobby_number"]: b["game_number"] for b in tft_blocks(draw, self.actor)}, {1: 2, 2: 1})

def test_note_when_nothing_is_ready(self):
    # finish every match of the 3-entrant bracket; results_context(...)["results_note"]
    # == "No results are waiting. The next step is on the Bracket & matches tab."

def test_row_queries_do_not_grow_with_matches(self):
    # CaptureQueriesContext around results_context for a 4-entrant and an 8-entrant
    # published single elimination (CompetitionCommandTests._registration makes entrants);
    # assertEqual(len(small), len(large))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd server && uv run pytest competitions/tests/test_results_tab.py -q`
Expected: FAIL, `ImportError` for `competitions.admin_results`.

- [ ] **Step 3: Extract `recordable` and implement `admin_results.py`** with the signatures above. Prefetch slots with entries, rounds and groups once per call (as `change_view` does at `admin.py:413-423`); `match_card` is called per row only on already-fetched objects.

- [ ] **Step 4: Run the new tests and the existing workspace tests**

Run: `cd server && uv run pytest competitions/tests/test_results_tab.py competitions/tests/test_workspace.py competitions/tests/test_tft_workspace.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add server/competitions/admin_workspace.py server/competitions/admin_results.py server/competitions/tests/test_results_tab.py
git commit -m "feat(competitions): build match-day result rows"
```

### Task 2: The Results tab, read and display

**Files:**
- Modify: `server/competitions/admin.py` (`change_view`: allowed tabs at line ~310, tab list at ~869, context)
- Modify: `server/competitions/templates/admin/competitions/workspace.html` (`{% elif tab == "results" %}` include)
- Create: `server/competitions/templates/admin/competitions/results/tab.html`, `results/match_row.html`, `results/tft_block.html`, `results/recorded_row.html`
- Modify: `server/competitions/static/competitions/workspace.css`
- Test: `server/competitions/tests/test_results_tab.py`

**Interfaces:**
- Consumes: `results_context` (Task 1).
- Produces: container ids the save views target: `cw-results-pending` (match rows and TFT blocks), `cw-results-note`, and per-row element ids `cw-result-match-<id>` and `cw-result-game-<id>`.

The tab is "Results", placed after "Bracket & matches", present when `can_view_matches` and the stage has a published draw. Each editable row is its own `<form>` (not a table row; a form cannot wrap `<tr>`) with `{% csrf_token %}`, `hx-post="{{ row.save_url }}"`, `hx-target="this"`, `hx-swap="outerHTML"`, hidden `entry_one`, `entry_two`, `series_length`, two `type="number"` score inputs (`min="0"`), a `result` select (`PLAYED` "Played", `FORFEIT_1` "<side one> wins by forfeit", `FORFEIT_2` "<side two> wins by forfeit", `DOUBLE_FORFEIT` "Double forfeit"), and a visible "Save" submit button so Enter in a score box submits. TFT blocks are forms the same way, with hidden `seats` (`seat_ids`) and one `type="number"` input `seat_<id>` (`min=1`, `max=len(seats)`) per seat, plus the note "Recorded placement is in-game placement + N." when `shift`. Read-only rows show the same content without inputs. A "Refresh" link reloads the tab.

- [ ] **Step 1: Write the failing tests** (class `ResultsTabTests`):

```python
def test_results_tab_lists_ready_match_form(self):
    competition, draw = self._draft(published=True)
    match = Match.objects.get(round__draw=draw, round__number=1, status=Match.Status.PENDING)
    response = self.client.get(workspace_url(competition.pk, "results"))
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, 'id="cw-result-match-%d"' % match.pk)
    self.assertContains(response, reverse("admin:competitions_results_match_save", args=[competition.pk, match.pk]))
    self.assertContains(response, "wins by forfeit")

def test_tab_is_listed_only_with_a_published_draw(self):
    competition, _ = self._draft()
    self.assertNotIn("Results", [t["label"] for t in self.client.get(workspace_url(competition.pk)).context["tabs"]])
    self.assertEqual(self.client.get(workspace_url(competition.pk, "results")).status_code, 404)

def test_viewer_sees_rows_without_forms(self):
    competition, _ = self._draft(published=True)
    self._grant_viewer("view_competition", "view_match")
    response = self.client.get(workspace_url(competition.pk, "results"))
    self.assertEqual(response.status_code, 200)
    self.assertNotContains(response, "hx-post")

def test_ended_competition_rows_are_read_only(self):
    # end the competition with the existing end command; GET results: no "hx-post"

def test_tft_tab_shows_placement_inputs_and_shift_note(self):
    draw = self._published(14)  # 7-player lobbies
    response = self._workspace(tab="results")
    self.assertContains(response, 'name="seat_', count=14)
    self.assertContains(response, "Recorded placement is in-game placement + 1.")
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd server && uv run pytest competitions/tests/test_results_tab.py -q -k Tab`
Expected: FAIL (404 for `tab=results`, `NoReverseMatch` for the save URLs).

- [ ] **Step 3: Implement.** Register both save URLs in `get_urls` now, pointing at stub views that return 405, so templates can reverse them; Tasks 3 and 4 replace the stubs:
  - `"<int:competition_id>/results/match/<int:match_id>/"` → `results_match_save_view`, name `competitions_results_match_save`
  - `"<int:competition_id>/results/tft/<int:game_id>/"` → `results_tft_save_view`, name `competitions_results_tft_save`

  Add `"results"` to the allowed tabs, raise 404 for it without a published draw, add the tab to the list, merge `results_context(...)` into the context only when `selected_tab == "results"`.

- [ ] **Step 4: Run tests**

Run: `cd server && uv run pytest competitions/tests/test_results_tab.py competitions/tests/test_workspace.py -q`
Expected: PASS.

- [ ] **Step 5: Commit** — `feat(competitions): add the Results tab to the workspace`

### Task 3: Save a head-to-head row

**Files:**
- Modify: `server/competitions/forms.py` (new `ResultRowForm`)
- Modify: `server/competitions/admin_results.py` (`RowChanged`, `record_match_row`)
- Modify: `server/competitions/admin.py` (`results_match_save_view`)
- Create: `server/competitions/templates/admin/competitions/results/match_saved.html`
- Test: `server/competitions/tests/test_results_save.py`

**Interfaces:**
- Consumes: `match_rows(draw, user, only=...)`, `ready_match_ids`, `recorded_rows` row shape, `results/match_row.html`, container ids (Tasks 1–2).
- Produces:
  - `ResultRowForm(forms.Form)`: hidden `entry_one`, `entry_two`, `series_length` (IntegerField); `side_one_score`, `side_two_score` (IntegerField, `required=False`, `min_value=0`); `result` (ChoiceField of the four values above). `clean()` sets `outcome` and `winner_position` (`FORFEIT_1` → `FORFEIT`, 1; `FORFEIT_2` → `FORFEIT`, 2) and requires both scores for `PLAYED` with the error "Enter both scores."
  - `class RowChanged(ValidationError)` in `admin_results.py`.
  - `record_match_row(*, actor, match_id: int, entry_ids: tuple[int, int], series_length: int, outcome: str, side_one_score: int | None, side_two_score: int | None, winner_position: int | None) -> Match`. Behaviour:
    1. Load the match with its slots. If its status is Final, raise `RowChanged("This match was already recorded: <result label>.")`.
    2. If the slots' resolved entry ids by position differ from `entry_ids`, raise `RowChanged("This match is now <A> vs <B>. Check the result and save again.")`. If `effective_series_length != series_length`, raise `RowChanged("This match is now <series label>. Check the result and save again.")`.
    3. Call `finalize_match(..., expected_revision=<competition.revision read now>)`. If it raises `ValidationError` and the competition's revision has moved since it was read, repeat steps 1–3 once; otherwise re-raise.

`results_match_save_view(request, competition_id, match_id)`: POST only (405 otherwise); `require_organizer(request.user, "competitions.change_match")` (raises PermissionDenied → 403); 404 when the match is not in this competition; the competition must not be ended (`ValidationError` message on the row). Record `before = ready_match_ids(draw)`, bind the form, call `record_match_row`. Responses (always 200 for row errors so htmx swaps them):
- Form or command error: `match_row.html` for the same row with the bound form's values and the errors.
- `RowChanged`: `match_row.html` rebuilt from the current match (current pairing and series), the typed scores kept, the message shown. If the match is Final, render its recorded row instead, with the message.
- Success: `match_saved.html`: the recorded row (with id `cw-result-match-<id>`, replacing the form) plus `<div hx-swap-oob="beforeend:#cw-results-pending">` containing `match_rows(draw, user, only=ready_match_ids(draw) - before)`, plus an out-of-band replacement of `#cw-results-note` when nothing remains ready.

- [ ] **Step 1: Write the failing tests** (`ResultsSaveTests`, borrowing the `test_workspace.py` helpers):

```python
def _post(self, competition, match, **data):
    slots = {s.position: s.resolved_entry_id for s in match.slots.all()}
    return self.client.post(
        reverse("admin:competitions_results_match_save", args=[competition.pk, match.pk]),
        {"entry_one": slots[1], "entry_two": slots[2], "series_length": 3, "result": "PLAYED", **data},
        HTTP_HX_REQUEST="true",
    )

def test_played_result_is_recorded_and_next_match_appears(self):
    competition, draw = self._draft(published=True)
    match = Match.objects.get(round__draw=draw, round__number=1, status=Match.Status.PENDING)
    response = self._post(competition, match, side_one_score=2, side_two_score=1)
    match.refresh_from_db()
    self.assertEqual((match.status, match.side_one_score, match.side_two_score), ("FINAL", 2, 1))
    final = Match.objects.get(round__draw=draw, round__number=2)
    self.assertContains(response, 'hx-swap-oob="beforeend:#cw-results-pending"')
    self.assertContains(response, 'id="cw-result-match-%d"' % final.pk)

def test_forfeit_and_double_forfeit(self):
    # result=FORFEIT_2 with no scores → outcome FORFEIT, winner = slot 2's entry
    # (second draw) result=DOUBLE_FORFEIT → outcome DOUBLE_FORFEIT, no winner

def test_invalid_score_returns_row_with_error_and_typed_values(self):
    response = self._post(competition, match, side_one_score=3, side_two_score=1)
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, "A final best-of score must have one winner at the win target.")
    self.assertContains(response, 'value="3"')
    # match still PENDING

def test_played_needs_both_scores(self):  # "Enter both scores."

def test_another_rows_save_does_not_fail_this_row(self):
    # two ready matches (use a 4-entrant bracket); load nothing, post match A, then post match B
    # with no revision anywhere in the data → both FINAL

def test_save_response_contains_only_saved_row_and_new_rows(self):
    # 4-entrant bracket: post match A; response does not contain 'cw-result-match-<B>'

def test_changed_pairing_is_refused_and_keeps_scores(self):
    # post with entry_two set to a different entry id → match still PENDING,
    # response contains "This match is now" and 'value="2"'

def test_already_recorded_is_reported(self):
    # finalize via finalize_match first, then post → "This match was already recorded"

def test_revision_race_is_retried_once(self):
    # patch competitions.admin_results.finalize_match with a side_effect that, on its first call,
    # bumps Competition.revision (Competition.objects.filter(pk=...).update(revision=F("revision")+1))
    # and raises ValidationError("Competition changed ..."), then delegates to the real function
    # → match FINAL, mock called twice

def test_viewer_without_change_match_gets_403(self):
    self._grant_viewer("view_competition", "view_match")
    # post → 403, match still PENDING

def test_get_is_not_allowed(self):  # 405
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd server && uv run pytest competitions/tests/test_results_save.py -q`
Expected: FAIL (stub view returns 405).

- [ ] **Step 3: Implement** `ResultRowForm`, `RowChanged`, `record_match_row`, `results_match_save_view` and `match_saved.html` as specified. Import `finalize_match` into `admin_results` at module level so the test can patch `competitions.admin_results.finalize_match`.

- [ ] **Step 4: Run tests**

Run: `cd server && uv run pytest competitions/tests/test_results_save.py competitions/tests/test_results_tab.py -q`
Expected: PASS.

- [ ] **Step 5: Commit** — `feat(competitions): save head-to-head results from the Results tab`

### Task 4: Save a TFT lobby game

**Files:**
- Modify: `server/competitions/admin_results.py` (`record_tft_row`)
- Modify: `server/competitions/admin.py` (`results_tft_save_view`)
- Create: `server/competitions/templates/admin/competitions/results/tft_saved.html`
- Test: `server/competitions/tests/test_results_save.py` (class `ResultsTftSaveTests`, borrowing the `TftWorkspaceTests` helpers)

**Interfaces:**
- Consumes: `RowChanged`, `tft_blocks`, `ready_game_ids`, `TftGameForm(data, seats=..., points=...)` (existing; its `TypedChoiceField`s accept a typed number), container ids.
- Produces: `record_tft_row(*, actor, game_id: int, seat_ids: frozenset[int], placements: dict[int, int]) -> LobbyGame`:
  1. If the game is recorded, raise `RowChanged("This game was already recorded.")`.
  2. If the lobby's active seat ids differ from `seat_ids`, raise `RowChanged("Players in this lobby changed. Check the placements and save again.")`.
  3. Call `record_tft_game` with the revision read now. Retry once on a moved revision, exactly as `record_match_row`.

`results_tft_save_view(request, competition_id, game_id)`: POST only; `require_organizer(request.user, "competitions.change_competition")`; 404 when the game is not in this competition. Parse hidden `seats` (comma-separated ints; a malformed value is a row error, not a 500). Bind `TftGameForm` with the current active seats and `expected_revision` set to the current revision (the form needs it; the guard, not the form, decides staleness). Responses mirror Task 3: block with errors and typed values; `RowChanged` → block rebuilt from current seats, typed values kept for seats still present, message shown; success → `tft_saved.html` with the recorded block (id `cw-result-game-<id>`) plus out-of-band new blocks (`ready_game_ids(draw) - before`) and note.

- [ ] **Step 1: Write the failing tests:**

```python
def _post_game(self, game, places, seats=None):
    seats = seats or self._seats(game)
    data = {"seats": ",".join(str(s.pk) for s in seats)}
    data.update({f"seat_{s.pk}": p for s, p in zip(seats, places)})
    return self.client.post(
        reverse("admin:competitions_results_tft_save", args=[self.competition.pk, game.pk]),
        data, HTTP_HX_REQUEST="true",
    )

def test_typed_placements_record_the_game_and_show_the_next(self):
    draw = self._published(16)
    game = self._game(draw, 1)
    response = self._post_game(game, range(1, 9))
    game.refresh_from_db()
    self.assertIsNotNone(game.recorded_at)
    self.assertContains(response, 'id="cw-result-game-%d"' % self._game(draw, 2).pk)

def test_duplicate_placement_is_an_error_on_the_block(self):
    # places [1, 1, 3, ..., 8] → "Place every seated player exactly once, 1 to 8.", not recorded

def test_changed_seats_are_refused(self):
    # post with seats missing one id → "Players in this lobby changed", not recorded

def test_malformed_seats_value_is_a_row_error(self):  # seats="x" → 200, not recorded

def test_change_match_alone_cannot_record_tft(self):
    # staff Organizer with view_competition, view_match, change_match only → 403

def test_checkmate_note_after_deciding_game(self):
    # reuse test_tft_checkmate's setup for a stage with a checkmate threshold; the deciding
    # save's response replaces #cw-results-note with "Checkmate decided this stage."
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd server && uv run pytest competitions/tests/test_results_save.py -q -k Tft`
Expected: FAIL (stub view returns 405).

- [ ] **Step 3: Implement** `record_tft_row`, `results_tft_save_view` and `tft_saved.html`.

- [ ] **Step 4: Run the competitions suite**

Run: `cd server && uv run pytest competitions -q`
Expected: PASS.

- [ ] **Step 5: Commit** — `feat(competitions): record TFT games from the Results tab`

### Task 5: Check it in the browser and run everything

**Files:** none unless the check finds a defect (then a test first, as above).

- [ ] **Step 1:** With the dev servers running, sign in as an organizer, open a published single-elimination competition's Results tab. Type a score in row B, save row A with Enter: row A becomes recorded, the next-round row appears, row B still holds its typed score. Choose "<team> wins by forfeit" and save. Open a TFT stage's Results tab, type placements, Enter.
- [ ] **Step 2:** `cd server && uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run python manage.py makemigrations --check --dry-run`
Expected: all pass, "No changes detected".
- [ ] **Step 3:** Commit any fixes.
