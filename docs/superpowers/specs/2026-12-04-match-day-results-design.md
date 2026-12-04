# Match-Day Results Table Design

Date: 2026-12-04
Status: Approved

## Intent

On match day one organizer sits at a laptop at the venue and types results as
players post them to Discord. Today that organizer types into a Google Sheet,
because the Registration Hub makes them open a separate page for every match:
open the match, choose "Enter result", fill the form, save, land on the match
page, go back to the workspace, find the next match. A 16-team bracket is about
15 of those loops, and a TFT day is one form per lobby per game.

This design adds one page where results go in as fast as they arrive: a table of
every match (and every TFT lobby game) that can be recorded now, where each row
saves on its own the moment the organizer presses Enter. When it works, the
organizer never needs the Google Sheet on match day.

This is project 2 of 3 in the organizer workflow redesign (project 1,
navigation and the tournament page, shipped in PR #10; project 3 is
registration review). Check-in and branding come later.

## How results arrive (from the user)

- Players post their scores to Discord. Players never report on the web, on
  purpose.
- The organizer enters each result as its Discord report arrives, not a whole
  round at once.
- Screenshots are optional at most; the app does not need to keep them.
- A no-show's opponent gets a free win (a forfeit).
- Both head-to-head brackets and TFT lobbies are played on match day.
- There is always a PC or laptop at the venue. Phones are out of scope.
- At least one organizer enters results; there may be more than one at once.

## Goals

- From the competition workspace, one tab lists everything that can be recorded
  right now for the selected stage, and every result is entered there without
  leaving the page.
- Head-to-head: two scores and Enter records a played match. A forfeit or double
  forfeit is one more choice on the same row.
- TFT: a lobby's next game is recorded by typing each player's placement and
  pressing Enter.
- When a result makes new matches ready (the winner moves on, a Swiss round or
  group fills), those rows appear without a reload.
- Two organizers can enter different results at the same time without either
  being told to reload.

## Non-goals

- Storing screenshots or any proof of a result.
- Correcting a recorded result. A recorded row links to the existing
  "Correct result" / "Correct game" pages, which show what a correction will
  undo before it is applied.
- Live (in-progress) scores, scheduling, series length changes, TFT lobby moves,
  generating Swiss rounds or TFT rotations, publishing. These stay where they
  are today.
- Check-in, phone layouts, branding.
- Any change to the rules for what a valid result is. The existing commands stay
  the authority.

## Anti-goals

The table fails, even if it technically works, if any of these happen:

- Something the organizer typed into a row they have not saved yet disappears
  because another row was saved, or because new rows appeared.
- A result is saved against a different pairing than the one the organizer saw.
  (Example: a correction elsewhere moved a different team into the slot while
  the organizer was typing.)
- An organizer's save fails only because someone else saved a different row a
  moment earlier.
- It is slower than the Google Sheet for the common case: a played match with
  two scores.

## Approaches

1. **Results tab in the competition workspace, rows saved with htmx (chosen).**
   Each row is a small form that posts to an admin view, which calls the same
   commands the single-match pages call (`finalize_match`, `record_tft_game`)
   and returns updated HTML. Unfold already ships htmx and Alpine, so nothing
   new is installed, and it stays in the Django admin as decided in project 1.
2. **Django's editable list (`list_editable`) on Match.** Rejected: it saves the
   whole page at once, writes the model directly and skips `finalize_match`
   (which advances winners, resolves byes, completes stages and records the
   change history), and cannot show TFT placements.
3. **A page in the public SvelteKit app.** Rejected: it needs organizer sign-in
   and a write API that do not exist, against the decision to use the Django
   admin until it cannot do the job.

The user chose approach 1.

## Design

### Where it lives

A new **Results** tab in the competition workspace
(`admin:competitions_competition_change`, `?tab=results`), next to Setup,
Entrants, Bracket, Standings and Changes. Like the other tabs it works on the
selected stage (`?stage=`). The tab shows when the stage's draw is published
and the user can view matches (see Permissions). The Bracket tab's existing
"Enter result" links stay.

Below the rows that can be recorded now, a **Recorded** section lists the
stage's recorded results, newest first, each with its correction link, so an
organizer who mistyped a score and reloaded can still reach the correction from
this tab. (My call: without it, a reload loses the way back to a typo.)

### Head-to-head stages (elimination, round robin, Swiss, groups)

One row per match that can be recorded now: the match is in a published round
of the published draw, both slots hold a real entrant, and its status is
Pending or Live. This is the same test `match_card` uses to show "Enter result".
For group stages, every group's ready matches are listed together, each labelled
with its group, so groups playing in parallel share one table.

Rows are ordered by round, then match number, in the order the Bracket tab shows
them. Each row shows the match code, the round (and group), the series rule
("Best of 3" / "Fixed 2 games"), and the two entrants with a score box beside
each.

Entering a result:

- **Played:** type side one's score, Tab, side two's score, Enter.
- **Forfeit:** choose which entrant wins by forfeit. Scores are not needed.
- **Double forfeit:** choose double forfeit. Neither entrant advances.

The row's default is Played; choosing a forfeit is one control on the row
(the builder picks the control, as long as the Played path stays two numbers and
Enter). Validation is the command's: a score that does not fit the series rule
comes back as an error on that row, and the row keeps what was typed.

### TFT stages

One block per lobby in the current published rotation, for that lobby's next
unrecorded game, when the existing rules allow recording it (it is the lobby's
earliest unrecorded game, the previous game is recorded, and checkmate has not
ended the stage). Each block shows the lobby and game number and one row per
seated player (seed and name) with a placement box. The organizer types each
player's in-game placement, 1 to the number of seated players, and presses
Enter. The same shifted-placement note the current form shows ("Recorded
placement is in-game placement + 2") appears for lobbies under 8.

Typed numbers, not selects, because typing 8 numbers is faster than opening 8
dropdowns. "Each place once" is checked by the existing `TftGameForm` rules and
the command, and errors show on the block.

When every lobby's games in the current rotation are recorded, or checkmate has
decided the stage, the tab says so and points to the Bracket tab, where the next
rotation is generated today.

### After a save

- The saved row turns into a recorded row in place: final scores (or "W / FF",
  "Double forfeit"), or the lobby's placements, with a link to the existing
  correction page when the organizer may correct it.
- Matches or lobby games that this save made ready are added to the table.
  Rows already in the table are not re-rendered, so anything typed in them
  stays.
- Results saved by another organizer appear on the next reload; the tab has a
  Refresh link. Their effect on this organizer's rows is covered by the next
  section.
- A Swiss round or group that this save finishes shows a note pointing to the
  Bracket tab for the next step, the same as the Bracket tab shows today.

### Two organizers at once

Every recorded result bumps the competition's revision, and the commands reject
a stale `expected_revision`. If each row carried the revision from page load,
the second organizer's every save would fail after the first organizer's save.
So a row does not carry the page's revision. Instead it carries what the
organizer saw:

- Head-to-head: the match id and the entrant in each slot (and the series rule
  shown).
- TFT: the game id and the seated players.

On save, the view checks that what the row shows still matches the database. If
it does, it calls the command with the competition's current revision. If not,
the row shows what changed ("This match is now Team A vs Team C. Check the
result and save again.") and re-renders with the current pairing, keeping the
typed scores. If the match was already recorded by someone else, the row says so
and shows the recorded result. A save that collides with another save in the
same instant (the revision moved between the check and the command) is retried
once by the view, which repeats the check first.

The commands' own locks and checks (already final, game already recorded,
previous game not recorded, seats changed) stay in force, and any error they
raise shows on the row.

### Permissions

The Results tab reuses the workspace's rules: it is hidden from users who cannot
view matches, and nothing is editable after the competition ends.

- Head-to-head rows are editable for users with `competitions.change_match`
  (what `finalize_match` requires).
- TFT blocks are editable for users with `competitions.change_competition` (what
  `record_tft_game` requires).
- The correction link follows the existing rules for "Correct result" and
  "Correct game".
- A user who can see the tab but lacks the permission for the selected stage's
  format sees the rows read-only (for example `change_match` without
  `change_competition` on a TFT stage). (My call: the tab follows view
  permission, and editing follows the stage's own command.)

Every save view re-checks permissions; the hidden tab is not the guard.

## Constraints

- Django admin with Unfold 0.102. Only Tailwind classes already compiled into
  Unfold's CSS work. htmx and Alpine are available from Unfold.
- `finalize_match` and `record_tft_game` remain the only way results are
  written. No direct model writes from the table.
- The page is used on a laptop. No phone layout.
- Tests are Django `TestCase` run with `uv run pytest` in `server/`, written
  first (TDD), as in project 1.

## Left to the builder

- The exact forfeit control and its keyboard behaviour, within the rule that the
  played path is two numbers and Enter.
- How the newly ready rows are inserted (for example htmx out-of-band swaps),
  within the rule that existing rows are not re-rendered.
- How the view works out which rows a save made ready (for example comparing the
  ready set before and after the command).
- Query counts: the tab should not run one query per row.
- Visual details of recorded rows and notes.
