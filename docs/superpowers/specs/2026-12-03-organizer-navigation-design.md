# Organizer Navigation and Tournament Page Design

Date: 2026-12-03
Status: Approved

## Intent

USEC wants every organizer to run whole events in the Registration Hub and leave
Challonge and Google Sheets behind. Today an organizer who opens the admin sees
fifteen database tables grouped by Django app and has no idea where to start
building a tournament. This design makes the admin read as a tool for running
events: a sidebar that lists only organizer jobs, a home page that says what
needs attention, and a tournament page that shows each division's state and the
next step.

This is project 1 of 3 in the organizer workflow redesign:

1. **Navigation and the tournament page** (this document)
2. Match-day results table: bulk result and forfeit entry from Discord
   screenshots, on one page (separate design)
3. Registration review: list and detail pages built for review (separate design)

Later, out of scope here: match-day check-in (planned for right after beta) and
admin branding to match the public site.

## How organizers work (from the user)

- The day before: take the approved teams, run a random seeding.
- Match day: check teams in and call no-shows (the no-show's opponent gets a free
  win); one organizer at a laptop types results as players post screenshots to
  Discord. Players never report scores on the web, on purpose.
- Organizers use a laptop or PC. Phones are out of scope.

Building an event takes four steps, in this order (confirmed by the user):

1. Games: add the game to the club catalogue (rare)
2. Tournaments: create the event and its divisions
3. Registrations: review and approve teams per division
4. Competitions: create the bracket from a division, set up stages, draw,
   publish

## Goals

- An organizer can start from the sidebar or the home page and reach every step
  of building and running an event without knowing the database model names.
- The sidebar shows organizer jobs only. Records organizers never edit by hand
  are out of the way.
- A tournament's page shows, for each division, where it stands and one button
  for the next step.
- The home page shows what needs attention right now.

## Non-goals

- Results entry, registration review screens, check-in and branding (see above).
- Any change to permissions, data rules or the commands behind admin actions.
- Phone layouts.
- A separate organizer app (see Approaches).

## Anti-goals

- Organizers losing access to anything they can do today. Hidden from the
  sidebar must not mean unreachable; old URLs keep working.
- A new status model or stored "workflow state" that can drift from the real
  data. Every status shown is computed from existing records.
- Showing an organizer a step they lack permission for.

## Constraints

- Stay in the Django admin with django-unfold 0.102. No new Python or JS
  dependencies; Unfold already ships htmx and Alpine.
- Permissions keep flowing through `is_organizer_staff` / `require_organizer`
  (`server/config/organizers.py`) and the existing `OrganizerStaffAdmin` /
  `GuardedReadOnlyAdmin` checks. Existing permission tests must keep passing.
- Competition creation keeps going through the existing views and
  `create_competition`; the bracket workspace stays where it is.

## Approaches

- **A. Restructure inside the Django admin (chosen).** Unfold settings for the
  sidebar and home page, plus custom admin templates and views for the
  tournament page. Reuses every existing permission check and command. The
  user's reasoning: the Django admin is powerful; use it until it can't do the
  job rather than build a second admin.
- **B. Separate organizer app in SvelteKit.** Most app-like, but every organizer
  command would need a new protected API duplicating the admin's permission and
  revision checks. Rejected as far more work and two systems to maintain.
- **C. Admin for setup, SvelteKit for match day.** Rejected: organizers would
  switch between two apps, recreating the "where do I go" problem.

## Design

### 1. Sidebar

Configure `UNFOLD["SIDEBAR"]` with explicit navigation
(`show_all_applications: False`):

```
EVENTS
  Tournaments        ← start here
  Registrations      (badge: count needing action)
  Competitions
SETTINGS
  Payments           → opens the single PaymentSettings form directly
  Games
  Banks
RECORDS              (collapsed)
  Payment attempts · Payment intents · Institutions
ACCESS               (superusers only)
  Users · Groups
```

- The user asked for Payments and Games under Settings.
- Each item carries a `permission` callback so it only shows to users who could
  open it today (the same `has_module_permission` / view checks).
- "Tournament games" leaves the sidebar; divisions are reached from their
  tournament's page. Its list URL keeps working.
- Registrations badge: registrations in `SUBMITTED` or `UNDER_REVIEW`. Clicking
  the item opens the list filtered to those statuses.
- *My call:* Banks under Settings (it is the catalogue Payments picks from, and
  organizers with sync permission refresh it there). Payment attempts, payment
  intents and institutions go under a collapsed Records section: rarely needed,
  but organizers may look up a payment by reference. Users and Groups are
  superuser-only.

### 2. Payments as a single settings page

`PaymentSettings` is a singleton (`id=1`). Settings → Payments opens its change
form directly, or the add form if it does not exist yet. The model's list page
redirects to the same place, so old links land correctly.

### 3. One name for divisions

The admin uses three names for the same thing: "Tournament games" (sidebar),
"Divisions" (tournament form) and "Tournament division" (create-competition
form). The admin will say **Division** everywhere: model `verbose_name`, the
inline title, list titles, labels. This is an options-only migration for
`TournamentGame`; table and field names do not change. The public site's
Vietnamese wording ("Nội dung thi đấu") is untouched.

### 4. Home page

Replace the model list on `/admin/` with a page built through
`DASHBOARD_CALLBACK` and an index template:

- **Needs attention:** counts that link to filtered lists. At minimum:
  registrations submitted and not yet picked up (`SUBMITTED`); registrations
  under review (`UNDER_REVIEW`), split out where approval is blocked on payment
  (using the same rule as `RegistrationAdmin._approval_needs_payment`).
- **Current and upcoming events:** tournaments that have not ended (or have no
  dates yet), soonest first, each linking to its tournament page and showing a
  one-line summary of its divisions' states.
- **Build a new event:** the four steps above as a short checklist, each step
  linking to where it happens ("Add tournament" goes to the tournament add form).

A count or section an organizer lacks permission for is not shown.

### 5. Tournament page

Above the existing edit form on a saved tournament's change page, add an
**event overview** panel listing its divisions. Each row shows:

- Game and division name
- Registration window: not open yet (with open date) / open (closes date) /
  closed
- Registrations: to review (`SUBMITTED` + `UNDER_REVIEW`), approved, and
  capacity if set
- Bracket state, decided by the first rule that matches (*my call*):
  1. No competition for the division: **No bracket**
  2. `Competition.ended_at` is set: **Ended**
  3. The competition has no stages: **Not set up**
  4. The earliest stage (by `sequence`) whose status is not Complete: its
     status (Draft, Ready, In progress, Awaiting resolution), prefixed with the
     stage name when the competition has more than one stage, for example
     "Playoffs · In progress"
  5. Every stage Complete: **Complete**

  This rule lives in one helper used by the overview panel and the home page's
  division summaries. The Competitions list's "Stage status" column
  (`CompetitionAdmin.stage_status`) switches to the same helper. Today that column
  reads only the first stage, so a finished group stage shows "Complete" while
  the playoffs are still running.
- **One next-step button**, chosen by the first rule that matches:

| Condition | Button | Goes to |
|---|---|---|
| Registrations waiting (`SUBMITTED` or `UNDER_REVIEW`) and no competition yet | Review registrations (N) | Registration list filtered to this division and those statuses |
| No competition yet and registration window has opened | Create bracket | The existing per-division create page (`admin:competitions_competition_create_for_division`) |
| Competition exists | Open bracket | Competition workspace |
| Otherwise (registration not open yet) | none; show "Registration opens …" | — |

Every row also links to edit the division.

Create bracket reuses the existing per-division create page
(`CompetitionAdmin.create_view`), which the division list's "Set up competition"
link already uses. It already preselects the division, calls
`create_competition`, and redirects to the workspace if a competition already
exists. No new route or query parameter is added.

A button is only shown when the user has the permission behind it (for example
`competitions.add_competition` for Create bracket); otherwise the row shows the
state without the button.

The edit form and its division inline stay below the panel, unchanged apart
from the Division naming.

## Left to the builder

- Visual layout of the home page and overview panel, using Unfold's components
  and template blocks (for example `change_form_before_template`).
- How badge and status counts are queried, as long as each page stays a small,
  fixed number of queries regardless of how many divisions or registrations
  exist.
- Exact wording of labels and empty states, in the admin's existing English.
- Tests: permission visibility of sidebar items and buttons, next-step rule
  selection, bracket-state rules (including multi-stage and ended
  competitions), and the Payments redirect.
