# TFT lobby seeding and re-seeding

Date: 2026-12-02. Branch: feat/tft-engine.

Status: **Implemented on branch feat/tft-engine (2026-12-02); pending final review
and merge.**

This covers how TFT players are ordered and placed into lobbies across a
stage and between stages. It is one part of the
[TFT tournament engine](../../TODO.md#51-tft-tournament-engine--next-priority)
(GENERAL-PLAN §5.1). Game result entry, point tables, Checkmate operation, and
public presentation belong to the wider TFT engine design and appear here only
where seeding depends on them. The existing win/loss Swiss bracket format is
unrelated and unchanged.

## 1. Decisions recorded

| Topic | Decision |
| --- | --- |
| Initial seed source | Fully random. No rank, LP, tier, or Riot API data is collected. |
| Lobbies smaller than 8 | Allowed. Missing seats remove the **top** placements: a 7-player lobby has no 1st place (placements 2–8), a 6-player lobby has no 1st or 2nd (3–8), and so on. |
| Re-seeding during a stage | In the first usable slice, together with snake lobbies and seeded stage handoffs. |
| Minimum lobby size | 6 when lobbies are generated, which happens after check-in. |
| No-shows after publication | Never redraw. The lobby plays short; below 6, the organizer may confirm one targeted move. |
| Checkmate stage | Exactly one full lobby of 8. |
| Standings tiebreaks | Per-stage preset (§4). `SIMPLE` (default): points → 1st places → top-4s → most recent placements → current seed. `RIOT` (strict option, matches the global/APAC rulebooks and VN National Finals): points → 2×1sts + other top-4s → placement counts → most recent placements → current seed. All by recorded placement. Revised 2026-12-02. |
| Points between stages | Per-stage switch, off by default: a stage may carry points from the previous stage (§4). Revised 2026-12-02 after comparing official formats. |
| Deferred | Progressive cuts inside a stage (run them as successive stages), split advancement, wildcards, rank-based seeding. |

## 2. Entrants

A TFT division is an individual division: `main_roster_size = 1` and
`substitute_limit = 0`. Registration already enforces exactly
`main_roster_size` main players and at most `substitute_limit` substitutes
(`registrations/services.py` `_validate_roster`), and
`TournamentGame.is_individual` is derived from those two fields. No new entry
type is needed. A TFT stage must refuse a competition whose division is not
individual.

## 3. Lobby count and sizes

For an incoming field of `N` active entrants:

- Lobby count `L = ceil(N / 8)`.
- Sizes differ by at most one: `N mod L` lobbies get `floor(N / L) + 1`
  seats, the rest get `floor(N / L)`.
- **Full lobbies take the lowest numbers.** Short lobbies are always the
  highest-numbered lobbies (e.g. 30 players → lobbies of 8, 8, 7, 7).
- When lobbies are generated, none may have fewer than **6** players. If the
  field would produce one (N = 9–11 or 17), the lobbies cannot be generated
  until the organizer changes the field. Fewer than 6 entrants cannot form a
  stage. This floor applies only at generation; no-shows after publication
  follow §7.

Every placement is recorded as the in-game result shifted by the missing
seats. A 7-player lobby records placements 2–8, so its winner is recorded as
2nd. Points, top-4 counts, and first-place counts all use the recorded
placement.

A Checkmate stage must be exactly one lobby of 8, because a short lobby has no
1st place and a checked player could never win.

## 4. Seed order

Each lobby rotation is built from an ordered list of active entrants:

| Situation | Order |
| --- | --- |
| First stage, first rotation | Random (`secrets.SystemRandom`, as existing draws do), stored as `StageEntry.seed`. |
| Later stage, first rotation | Final standing rank in the previous stage among its qualifiers (best rank = seed 1). |
| Any re-seed inside a stage | Current standing in this stage. |

Standings, used for re-seeds, cutoffs, handoff ranks, and the champion, are
computed over the stage's **points pool**: the games of this stage, plus, when
the stage carries points, the previous stage's pool (so a chain of carrying
stages shares one pool, like a tournament day in the official rulebooks). A
stage that does not carry points starts its pool at zero.

Each stage picks a tiebreak preset:

`SIMPLE` (default):

1. Total points in the pool.
2. Most recorded 1st places.
3. Most recorded top-4 placements.
4. Best recorded placement in the most recent pool game, then the one before
   it, and so on back to the pool's first game.
5. Better seed in the rotation the entrant is currently in.

`RIOT` (strict option, from the TFT Global & Regional rulebook §14 and the
APAC rulebook §6):

1. Total points in the pool.
2. Highest `2 × 1sts + top-4s excluding 1sts`.
3. Most 1st places, then most 2nd places, … through 8th.
4. Best recorded placement in the most recent pool game, then the one before
   it, and so on.
5. Better seed in the current rotation.

The rulebooks break remaining re-seed ties randomly. Both presets use the
current seed instead, so standings stay reproducible for fingerprints and
corrections. The seed itself was random (first stage) or earned (later
stages).

"Most recent game" orders pool games by stage sequence, then game number.
All entrants in a carrying stage came from the previous stage, so all of them
have the earlier pool games.

TFT stage handoffs keep the qualifiers' rank order. The existing random
shuffle in `generate_next_stage_draw` stays as is for bracket formats.

## 5. Placing seeds into lobbies

Each stage chooses one placement method for its re-seeds and, for later
stages, its first rotation. A random first stage behaves the same under
either method.

**Snake (default).** Walk the seed list in rows of `L`. Even rows fill lobbies
1 → L, odd rows fill L → 1. A lobby that has reached its size from §3 is
skipped. Each lobby gets a similar spread of strong and weak players.

> 30 players, 4 lobbies (8, 8, 7, 7): seeds 1–4 → lobbies 1, 2, 3, 4;
> seeds 5–8 → 4, 3, 2, 1; … seeds 25–28 → 1, 2, 3, 4; seeds 29–30 go
> backwards, skip the full lobbies 4 and 3, and land in 2 and 1.

**Stacked.** Fill lobby 1 with the first seeds up to its size, then lobby 2,
and so on, so the top of the standings plays together. Short lobbies are at
the bottom of the standings.

## 6. Rotations and re-seeding

A stage plays a fixed number of games `G`. The organizer sets a re-seed
interval `R` (games per rotation) or turns re-seeding off. Games 1…R use
rotation 1, games R+1…2R use rotation 2, and so on. The last rotation may be
shorter than `R`.

- Rotation 1 is created and published with the stage draw. Organizers
  generate it after check-in closes, once absent players are marked withdrawn.
- Rotation `k + 1` can only be generated once every game in rotation `k` has
  a recorded result. It is saved privately as a draft, previewed, then
  published by the organizer, like the existing Swiss rounds.
- Every rotation stores the standings it was built from as a source
  fingerprint.
- Withdrawn or disqualified entrants are left out of the next rotation, and
  §3 sizes are recalculated from the remaining field.

## 7. No-shows and withdrawals after publication

A published rotation is never redrawn because an entrant is missing. Players
may already have seen their lobby or joined it in game.

- **Draw late.** The main defence is generating each stage's first rotation
  after check-in closes (§6), when the §3 floor is cheap to satisfy.
- **Play short.** An entrant who withdraws or is disqualified after
  publication leaves an empty seat. That lobby plays short, and the §3 rule
  removes its top placements (one empty seat → no 1st place). Other lobbies
  are untouched.
- **Targeted move below 6.** If a lobby falls below 6 players before its next
  game starts, the organizer is offered one move: the lowest-seeded player
  (highest rotation seed number) in the largest lobby moves into the short
  lobby. It is offered only when that largest lobby has at least 7 players, so
  the move never pushes another lobby below 6. The move needs organizer
  confirmation, never runs automatically, and is recorded as a `ChangeSet`.
  The organizer may decline it and play the lobby short. No other seat
  changes.
- **Mid-stage.** An entrant who leaves during a rotation is excluded from the
  next re-seed, which rebalances the lobbies (§6).
- Seat changes never change the rotation's source fingerprint, so they do not
  trigger §8 regeneration.
- Filling an empty seat from a waitlist or replacement is outside this design;
  it belongs to the TODO §5.1 withdrawals and replacements policy.

## 8. Corrections

A corrected game result can change the standings that later rotations were
built from. The fingerprint covers standings only, not seat changes from §7.

- **Draft or published but unplayed rotations** whose fingerprint no longer
  matches are superseded and regenerated. A published one needs organizer
  confirmation on an impact screen before republishing, matching existing
  correction flows.
- **Rotations with any recorded game** are never reshuffled. Their lobbies
  stay as played; standings, later seeds, and qualification are recalculated.
- Every correction and regeneration is recorded as a `ChangeSet` with actor,
  timestamp, and internal reason.

## 9. Proposed data shape

Reuse `Competition`, `CompetitionEntrant`, `Stage`, `StageDraw`,
`StageEntry.seed`, publication states, and `ChangeSet`. TFT does not use
`Round`, `Match`, or `MatchSlot`.

- `Stage`: new TFT format(s) from the engine design, plus fixed game count,
  re-seed interval (nullable = off), and placement method (`SNAKE` / `STACKED`).
- `LobbyRotation`: draw, number, first/last game number, version, state
  (`DRAFT` / `PUBLISHED` / `SUPERSEDED`), method used, source fingerprint,
  published time. One current rotation per (draw, number).
- `Lobby`: rotation, number, size at generation (6–8). The current size
  comes from its active seats, so it can drop below 6 after §7 no-shows.
- `LobbySeat` changes from §7 (vacated seat, targeted move) are kept as
  history rather than deleted.
- `LobbySeat`: lobby, stage entry, rotation seed. Unique per (rotation,
  entry) and per (rotation, seed).
- Game and placement records belong to the engine design and reference
  `Lobby` and `LobbySeat`.

## 10. Public view

Published rotations show each lobby's players with their rotation seed and
current standing. Drafts and superseded rotations stay private, as with other
draws.

## 11. Proof expected

- Unit tests for §3 sizes across N = 6–256, including the blocked fields.
- Snake and stacked placement golden tables, including the 30-player example.
- Tiebreak ordering under both presets, including entrants who only played in
  short lobbies, and a case where `SIMPLE` and `RIOT` disagree.
- Carried points: a two-stage chain where the second stage's standings and
  re-seeds include the first stage's games.
- Recorded-placement validation for 6-, 7-, and 8-player lobbies.
- Correction cases: an unplayed draft, an unplayed published rotation, and a
  rotation with played games.
- No-show cases: a withdrawal after publication leaves other lobbies and the
  fingerprint unchanged; a lobby under 6 offers exactly one move only when the
  largest lobby has at least 7; a declined move plays the lobby short.
- Handoff seeding keeps rank order across a two-stage TFT competition.
