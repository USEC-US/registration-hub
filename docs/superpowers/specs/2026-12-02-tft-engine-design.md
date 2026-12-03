# TFT tournament engine (first slice)

Date: 2026-12-02. Branch: feat/tft-engine.

Status: **Implemented on branch feat/tft-engine (2026-12-02); pending final review
and merge.**

This is the wider engine design that the approved
[TFT seeding design](2026-12-02-tft-seeding-design.md) defers to. Together
they cover the first usable TFT slice of
[TODO §5.1](../../TODO.md#51-tft-tournament-engine--next-priority)
(GENERAL-PLAN §5.1). Where this document and the seeding design overlap, the
seeding design's numbered rules stand and are referenced, not restated.

## 1. Intent

The club needs to run solo TFT tournaments soon. The last one (FPT Shop
University Tour 2026, south region) was operated in a spreadsheet: 16 lobbies,
Bo3 per lobby, 8→1 points per game, top players of each lobby advancing through
further lobby rounds to semifinals and a final. This slice replaces that
spreadsheet with the existing competition system: organizers operate it in
Django Unfold, players and spectators follow lobbies and standings on the
public SvelteKit page.

**Success:** staff can run a multi-lobby solo tournament from approved entries
through qualifier stages to a points final, record every game's placements,
correct mistakes safely, and declare the winner — without a spreadsheet.

## 2. Goals, non-goals, anti-goals

Goals (this slice):

- TFT stages inside the existing `competitions` app, using `Competition`,
  `CompetitionEntrant`, `Stage`, `StageDraw`, `StageEntry`, publication,
  organizer permissions, revision checks, and `ChangeSet`.
- Lobby generation, rotations, re-seeding, no-show handling, and handoff
  seeding exactly as the seeding design specifies.
- Organizer entry of every player's placement for every game.
- Per-stage placement point table (default 8→1).
- Two advancement modes: **overall Top-N** and **per-lobby Top-N**.
- A points-decided final stage that declares the champion.
- Safe corrections that recalculate standings, re-seeds, qualification, and
  champion.
- Read-only public lobbies, game results, standings, and progression.

Non-goals (deferred, in this order of likelihood):

- **Checkmate finals** — next slice, as an option on a final TFT stage
  (threshold, maximum games). Decided 2026-12-02. Delivered 2026-12-03 as
  `Stage.tft_checkmate_threshold`: in-game 1st wins (short lobbies too), the
  threshold uses standings points including carried points, and after a
  correction the earliest Checkmate decides.
- **Manual lobby assignment** (organizer swaps seats in a draft rotation
  before publishing) — rare; folded into the Checkmate slice or a third slice
  of its own. Decided 2026-12-02. Until then, seeds stay random per the
  seeding design and fixes go through withdrawals and the targeted move.
- Progressive cuts inside a stage, wildcards, rank-based seeding (per the
  seeding design). Official events (Tactician's Crown, VN National Finals)
  run their cuts as successive short stages, which this slice supports with
  point carryover (§6).
- **Split advancement**, where the top of one stage skips ahead (e.g. the top
  4 of a Round of 16 go straight to the finals while 5th–12th play another
  game for the last spots). Today a stage takes players only from the stage
  right before it. Deferred 2026-12-02, with wildcards. Until then, the
  closest shape is having every qualifier play the extra stage.
- Fixed lobby pairing (lobby 1+2 → next lobby 1). Rejected 2026-12-02 in
  favour of per-lobby Top-N plus placement-ordered seeding.
- Player-submitted results, Riot API integration, realtime push (Section 6).
- Double Up and 4v4 (team entrants).
- Mixing TFT stages with bracket formats in one competition.

Anti-goals — the slice fails even if it "works" when:

- A published lobby is silently reshuffled (seeding design §7, §8).
- A correction loses the record of what was originally entered.
- Organizers need the spreadsheet alongside it to know who advances.
- TFT special cases leak into the elimination, round-robin, or Swiss code
  paths beyond the shared format/handoff dispatch points.

## 3. Constraints

- Individual divisions only (seeding design §2).
- Lobby sizes 6–8 at generation, short lobbies lose top placements (§3).
- Organizer operations stay in Unfold; public views stay read-only; organizer
  UI is English, public TFT presentation supports English and Vietnamese like
  Swiss.
- All mutations use the existing `_lock_competition` + `expected_revision`
  pattern and record a `ChangeSet`.

## 4. Approaches

| Approach | Trade-off | Outcome |
| --- | --- | --- |
| **Swiss-style inside `competitions`**: `TFT` format, settings as `Stage` columns with check constraints, pure logic in `tft.py`, commands in `tft_commands.py`. | Reuses lifecycle, handoff, publication, and admin wiring with no cross-app imports; `competitions` grows by two focused modules. | **Chosen** by the user on 2026-12-02: `competitions` is the competition service for all tournaments. |
| Separate `tft` Django app. | Cleaner folder boundary, but `Stage.format`, lifecycle, and handoff code would import back and forth. | Rejected. |
| Model lobbies as `Match` with 8 slots. | Head-to-head assumptions everywhere; ruled out by the seeding design §9. | Rejected. |

## 5. Competition shape

- A competition is either all-TFT or has no TFT stages. Stage-plan
  validation (`validate_stage_plan`, format availability, reordering) refuses
  mixing. *(Builder's call recorded here: it keeps handoff and qualification
  rules in one model; mixing is a non-goal.)*
- Any TFT stage may be the only stage or the final stage. The final stage
  declares the champion (§9). A non-final TFT stage must have an advancement
  mode.
- The first stage's entrants are the selected active entrants, as today.
  Later stages take the immediately preceding stage's confirmed qualifiers.

## 6. Stage settings

New `Stage.Format.TFT = "TFT"`. Settings, all locked at the competition's
first publication (the existing lock point for Swiss and round-robin rules):

| Field | Rule |
| --- | --- |
| `tft_game_count` (G) | 1–20. Required. |
| `tft_reseed_interval` (R) | Null = off, else 1 ≤ R < G. |
| `tft_placement_method` | `SNAKE` (default) / `STACKED`. |
| `tft_points` | JSON list of 8 non-negative integers, non-increasing, index 0 = 1st place. Default `[8,7,6,5,4,3,2,1]`. |
| `tft_advancement_mode` | `OVERALL` / `PER_LOBBY`; null only on the final stage. |
| `advancement_count` | Reused. Overall: qualifiers from the whole stage. Per-lobby: qualifiers from each lobby, 1–5 (must be below the 6-player floor). |
| `tft_tiebreak_preset` | `SIMPLE` (default) / `RIOT` (strict; seeding design §4). |
| `tft_carry_points` | Boolean, default false. True: this stage's standings include the previous TFT stage's points pool. Invalid on the first stage. |

Check constraints follow the existing Swiss pattern (TFT fields null unless
`format = "TFT"`). `series_mode`/`default_series_length`, win/draw/loss
points, and `tiebreaks` are unused by TFT; the TFT form fills them with their
current defaults and hides them. The TFT tiebreak order comes from
`tft_tiebreak_preset`.

Defaults stay lenient for community events. The `RIOT` preset plus carried
points let organizers follow the official global/APAC structure (decided
2026-12-02). For example, Tactician's Crown's Day 2 runs as four TFT stages of
2, 2, 2 and 1 games with overall Top-N cuts, all carrying points from Day 1.
A carrying stage keeps its own points table: carried totals are summed as
recorded in each earlier stage. If two stages in one pool use different
tables, the admin form warns but allows it.

- **Per-lobby requires re-seeding off.** Per-lobby cuts need lobbies that
  stay together for the whole stage, so `PER_LOBBY` with a non-null
  `tft_reseed_interval` is invalid.
- **Field size:** a TFT stage accepts 6–1024 entrants (128 lobbies), so
  large open events (e.g. Vegas Open–sized fields) fit. Bracket formats keep
  the existing 256 cap (`MAX_ENTRANTS`); TFT gets its own constant, and
  `validate_stage_field` applies it by format. Decided 2026-12-02. The game
  count does not limit the field: 128 lobbies × 20 games = 2,560 games,
  within the existing 16,384 budget.
- **Field validation** (`validate_stage_field`): incoming field 6–1024 and not
  a blocked size (seeding §3). Outgoing count is `advancement_count` for
  overall mode and `L × advancement_count` for per-lobby mode, where
  `L = ceil(N/8)`; when N is unknown (later stage before handoff) it is
  pending, like threshold Swiss. The outgoing count must itself be a valid
  TFT field for the next stage. A stage's "match budget" is `L × G` games,
  checked against the existing `MAX_MATCHES`.

## 7. Data model

Per seeding design §9, plus game records:

- `LobbyRotation` — draw, number, first/last game number, version, state
  (`DRAFT`/`PUBLISHED`/`SUPERSEDED`), placement method used, source
  fingerprint, published_at. One non-superseded rotation per (draw, number).
- `Lobby` — rotation, number, size at generation (6–8).
- `LobbySeat` — lobby, stage entry, rotation seed, `vacated_at` (null =
  active), `moved_from` (nullable seat, for the §7 targeted move). Seats are
  never deleted. Unique active seat per (rotation, entry); unique
  (rotation, seed).
- `LobbyGame` — lobby, game number (within the stage), `recorded_at`
  (null = not played). Created with the rotation for each game in its range.
- `GamePlacement` — game, seat, `in_game_placement` (1..k). Unique per
  (game, seat) and per (game, in_game_placement).

The **recorded placement** is `in_game_placement + (8 − k)`, where `k` is the
number of placements entered for that game (seeding design §3). It is derived,
not stored, so a correction cannot leave it stale. Points come from
`stage.tft_points[recorded − 1]`, also derived.

## 8. Operating a stage

All commands live in `tft_commands.py`, require
`competitions.change_competition`, lock the competition, check its revision,
and record a `ChangeSet`.

1. **Generate rotation 1** after check-in (withdraw absentees first). First
   stage: random seeds via the existing saved random draw. Later stage: the
   successor draw (§10). Sizes from §3, placement method from §5 of the
   seeding design. Saved as a draft draw.
2. **Publish** with the stage draw, through the existing publication flow.
3. **Record a game:** the organizer picks a lobby and game number and enters
   one in-game placement per active seat. Validation: exactly the lobby's
   active seats, placements a permutation of 1..k, and k ≥ 1. The previous
   game number in the same lobby must already be recorded. Recording sets
   `recorded_at`.
4. **Re-seed** (when R is set): once every game of rotation k is recorded,
   the organizer generates rotation k+1 as a draft from current standings,
   previews it, and publishes it, as for Swiss rounds (seeding §6).
5. **No-shows** follow seeding design §7. Withdrawal or disqualification after
   publication vacates the seat (`vacated_at`) in every unplayed game of the
   current rotation. The targeted move is offered on the lobby's admin page
   only under the §7 conditions.
6. **Stage completion:** when all G games of every lobby are recorded, the
   stage is `COMPLETE` (final stage) or awaits advancement confirmation
   (non-final), using the existing stage statuses.

The existing entrant lifecycle (`preview_entrant_transition` /
`apply_entrant_transition`) gains a TFT projection. Withdraw/disqualify
vacates seats as above. Restore re-activates the entrant for the next
rotation or stage, but never re-seats them in a published rotation. Recorded
placements are never removed by a lifecycle change.

## 9. Standings, qualification, champion

Standings follow seeding design §4: they are computed over the stage's points
pool with the stage's tiebreak preset. Both presets end with the current seed,
which is unique, so the order is total and **cutoff ties never arise**; TFT
never creates a `TieResolution`.

- Withdrawn or disqualified entrants keep their recorded games in history and
  in public standings, marked with their status. They are not eligible to
  qualify or win; the next eligible entrant takes the place.
- **Overall Top-N:** the first N eligible entrants in stage standings.
- **Per-lobby Top-N:** for each lobby, the first N eligible entrants by
  standing among that lobby's players. Because re-seeding is off, a lobby's
  players are its seats in the single rotation.
- **Champion:** the first eligible entrant in the final stage's standings,
  set as `Stage.champion` when the stage completes. The existing competition
  end/reopen flow applies. Its TFT candidate is the current standings leader.

`stage_qualification` gains a TFT branch returning the same snapshot shape
(`qualification_state`, `qualifier_entry_ids`, `fingerprint`, `block_reason`).
Its fingerprint covers every current recorded placement and entrant
eligibility, so any correction changes it.

## 10. Handoff into the next stage

`generate_next_stage_draw` keeps its random shuffle for bracket formats. For a
TFT destination it orders qualifiers instead of shuffling:

- From an **overall** stage: by final stage standing (pool standing when the
  stage carries points).
- From a **per-lobby** stage: by rank within their own lobby first (all lobby
  winners, then all 2nds, …), and within the same lobby rank by stage
  standing.

That order becomes `StageEntry.seed` and is placed with the destination
stage's snake/stacked method. `_source_field`'s expected-count check uses §6's
outgoing count. Organizer confirmation, the source fingerprint, and
`validate_draw_source` work as today.

## 11. Corrections

A recorded game's placements can be corrected through a preview → impact →
confirm flow like the existing `preview_correction`:

- The `ChangeSet` stores the before and after placements, actor, timestamp,
  and internal reason. This is the result history.
- Impact recalculates standings, later rotations (seeding design §8: unplayed
  drafts/published rotations with a stale fingerprint are superseded and
  regenerated; played rotations keep their lobbies), qualification, any saved
  successor draw (existing `project_handoff_corrections`), and the champion.
- A correction that would change a published successor stage's field is
  shown on the impact screen. It needs the same confirmation the existing
  handoff corrections require.
- With carried points, a correction in an earlier stage also changes the
  standings of every later stage in the same pool. The impact walks the chain
  stage by stage and applies the same rotation rules in each one.

## 12. Organizer UI (Unfold)

Extend the existing stage admin workspace rather than adding new admin sites:

- TFT stage form with the §6 fields and live validation.
- Rotation view: lobbies with seats and seeds, draft/published state, and the
  generate / preview / publish / regenerate actions.
- Game entry: one form per lobby game with a placement select per active seat
  (1..k, each used once). Shows the derived recorded placement and points
  before saving.
- Correction and targeted-move confirmations reuse the existing impact
  screen.

## 13. Public view (SvelteKit)

On the existing bracket page, a TFT stage renders instead of a bracket:

- **Standings table:** rank, player, points, 1sts, top-4s, per-game recorded
  placements, status (qualified / eliminated / withdrawn). Carried points
  appear as a separate "carried" column next to this stage's points, so the
  total is explainable. The tiebreak preset is named under the table.
- **Lobbies** of each published rotation: lobby number, players with rotation
  seed and current standing, per-game placements and points. A short lobby
  shows which top placements it lacks.
- **Progression:** qualifiers and champion, using the existing stage
  qualification and champion fields.

The API adds `tft_rules`, `tft_standings`, and `tft_rotations` to
`PublicStageSerializer`, following the `swiss_rules` / `swiss_standings`
pattern. Drafts and superseded rotations, organizer identities, and internal
reasons stay private.

## 14. Proof expected

The seeding design §11 list (lobby-size tests extended to N = 6–1024), plus:

- A 1024-player stage: generation, standings, and the public serializer stay
  within a few queries, not one per lobby or player.

- A Crown-shaped chain (40 → 32 → 24 → 16 → 8, `RIOT`, carried points)
  produces the expected cuts and finals field.
- Recorded-placement derivation and points for k = 6, 7, 8 and custom tables.
- Game entry validation: wrong seat set, duplicate placement, out-of-order game.
- Overall and per-lobby qualification, including withdrawn entrants inside
  the cutoff, and the per-lobby + re-seed constraint.
- Handoff seed order from both modes across a three-stage competition.
- Correction impact on standings, an unplayed later rotation, a saved
  successor draw, and the champion.
- Champion declaration on a final points stage.
- Public serializer privacy (no drafts, no reasons) and a browser journey:
  publish → record → re-seed → hand off → final → champion.
- An operating/testing guide in `docs/testing/competition-tft.md`, like the
  other formats.

## 15. Left to the builder

- Exact column names, migration split, and admin layout details.
- Whether the rotation/lobby/seat/game rows are created in one command or
  lazily, as long as published rows never change except as §8 and §11 allow.
- Performance shortcuts for standings, if needed. The field is at most 1024
  players and 20 games (about 20k placements), so computing standings on read
  is the default.
