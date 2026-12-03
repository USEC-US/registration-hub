# Organizer Navigation and Tournament Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Django admin read as an organizer tool: a job-based sidebar, a "needs attention" home page, and a tournament page that shows each division's state and next step.

**Architecture:** Everything stays in the Django admin (django-unfold 0.102). The sidebar and home page are Unfold settings (`SIDEBAR`, `DASHBOARD_CALLBACK`) backed by small callback modules. Status is always computed from existing records by two pure helpers (`bracket_state`, `division_overview`) that the tournament page, home page and competitions list share. No new models, dependencies or permissions.

**Tech Stack:** Django 6, django-unfold 0.102, Django `TestCase` run through pytest (`uv run pytest` in `server/`).

**Spec:** `docs/superpowers/specs/2026-12-03-organizer-navigation-design.md`

## Global Constraints

- Stay in the Django admin with django-unfold 0.102. No new Python or JS dependencies.
- Permissions flow through `config.organizers.is_organizer_staff` / `require_organizer` and the existing admin `has_*_permission` methods. Existing permission tests must keep passing.
- Every status shown is computed from existing records; no stored workflow state.
- Hidden from the sidebar must not mean unreachable: existing admin URLs keep working.
- Never show a link or button for something the user lacks permission to open.
- Admin copy is English. The admin calls `TournamentGame` "Division" everywhere; table and field names do not change.
- Each page runs a fixed number of queries regardless of how many divisions or registrations exist.
- Work happens on a feature branch cut from `staging`. Run `uv run ruff format .` and `uv run ruff check .` in `server/` before each commit.

## Review Focus

1. **Organizer without a permission** (for example no `competitions.add_competition`): sees the division's state but no Create bracket button, and no sidebar item they cannot open. Pinned in Tasks 4 and 6.
2. **Tournament with no divisions, or not yet saved (add form):** the overview panel shows an empty state on change and does not render on add. Pinned in Task 6.
3. **Division with an ended competition that still has unreviewed registrations:** shows Ended and Open bracket, never Review registrations (the rule only offers review before a competition exists). Pinned in Task 5.
4. **PaymentSettings row missing on a fresh database:** Settings → Payments opens the add form, not a 404. Pinned in Task 3.
5. **Registrations badge with zero items:** no badge rendered (callback returns `None`, not `0`). Pinned in Task 4.

---

### Task 1: Call divisions "Division" everywhere in the admin

**Files:**
- Modify: `server/tournaments/models.py` (`TournamentGame.Meta`)
- Create: `server/tournaments/migrations/0006_alter_tournamentgame_options.py` (generated)
- Modify: `server/tournaments/admin.py` (`TournamentGameInline` title, `TournamentAdmin.division_count` description stays "Divisions")
- Modify: `server/competitions/forms.py` (`NewCompetitionForm.tournament_game` label)
- Test: `server/tournaments/tests/test_admin_navigation.py` (new)

**Interfaces:**
- Produces: `TournamentGame._meta.verbose_name == "division"`, `verbose_name_plural == "divisions"`.

- [ ] **Step 1: Write the failing test**

```python
class DivisionNamingTests(TestCase):
    def test_tournament_game_is_called_division(self):
        self.assertEqual(TournamentGame._meta.verbose_name, "division")
        self.assertEqual(TournamentGame._meta.verbose_name_plural, "divisions")

    def test_new_competition_form_says_division(self):
        self.assertEqual(NewCompetitionForm().fields["tournament_game"].label, "Division")
```

- [ ] **Step 2: Run it and see it fail**

Run: `uv run pytest tournaments/tests/test_admin_navigation.py -v`
Expected: FAIL (`'tournament game' != 'division'`).

- [ ] **Step 3: Set `verbose_name = "division"` and `verbose_name_plural = "divisions"` on `TournamentGame.Meta`, label `NewCompetitionForm.tournament_game` "Division", and run `uv run python manage.py makemigrations tournaments -n alter_tournamentgame_options`.**

The inline picks up the new name from the model; remove any hard-coded "Tournament game" strings in `tournaments/admin.py` if present.

- [ ] **Step 4: Run the test, the migration check and the existing tournament tests**

Run: `uv run pytest tournaments competitions/tests/test_admin.py -q && uv run python manage.py makemigrations --check --dry-run`
Expected: all pass; "No changes detected".

- [ ] **Step 5: Commit**

```bash
git add tournaments competitions/forms.py
git commit -m "feat(admin): call tournament games divisions"
```

---

### Task 2: One bracket-state rule

**Files:**
- Create: `server/competitions/status.py`
- Modify: `server/competitions/admin.py:918-920` (`CompetitionAdmin.stage_status`)
- Test: `server/competitions/tests/test_status.py` (new)

**Interfaces:**
- Produces: `bracket_state(competition: Competition | None) -> str` in `competitions/status.py`. Reads `competition.stages` through `.all()` so callers can `prefetch_related("stages")` and pay no extra query per competition.

Rules, first match wins (exact strings):
1. `None` → `"No bracket"`
2. `competition.ended_at` set → `"Ended"`
3. no stages → `"Not set up"`
4. earliest stage by `sequence` whose status is not `COMPLETE` → its `get_status_display()`, prefixed `"<stage.name> · "` when the competition has more than one stage
5. otherwise → `"Complete"`

- [ ] **Step 1: Write the failing tests**

One test per rule, plus the multi-stage case the spec calls out:

```python
def test_none_is_no_bracket(self):
    self.assertEqual(bracket_state(None), "No bracket")

def test_ended_wins_over_stage_status(self): ...        # ended_at set, stage IN_PROGRESS -> "Ended"
def test_no_stages_is_not_set_up(self): ...             # -> "Not set up"
def test_single_stage_shows_plain_status(self): ...     # one READY stage -> "Ready"
def test_first_unfinished_stage_named_when_multi_stage(self):
    # stage 1 "Groups" COMPLETE, stage 2 "Playoffs" IN_PROGRESS
    self.assertEqual(bracket_state(competition), "Playoffs · In progress")
def test_all_stages_complete_is_complete(self): ...     # -> "Complete"
def test_prefetched_stages_need_no_queries(self):
    competition = Competition.objects.prefetch_related("stages").get(pk=...)
    with self.assertNumQueries(0):
        bracket_state(competition)
```

Build fixtures with `Competition.objects.create(tournament_game=division)` and `Stage.objects.create(competition=..., sequence=..., name=..., status=...)` (fill the model's other required fields with defaults). Ended competitions need `ended_stage` too (see the model's check constraint).

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest competitions/tests/test_status.py -v`
Expected: FAIL (`ModuleNotFoundError: competitions.status`).

- [ ] **Step 3: Implement `bracket_state` and make `CompetitionAdmin.stage_status` return `bracket_state(obj)`; add `"stages"` to the changelist queryset's `prefetch_related`.**

- [ ] **Step 4: Run the new and existing competition admin tests**

Run: `uv run pytest competitions/tests/test_status.py competitions/tests/test_admin.py competitions/tests/test_workspace.py -q`
Expected: PASS. If an existing test asserted `"Not configured"`, update it to `"Not set up"`.

- [ ] **Step 5: Commit**

```bash
git add competitions/status.py competitions/admin.py competitions/tests
git commit -m "feat(admin): show a competition's current stage, not its first"
```

---

### Task 3: Settings → Payments opens the single form

**Files:**
- Modify: `server/registrations/admin.py` (`PaymentSettingsAdmin`)
- Test: `server/registrations/tests/test_payment_settings.py` (extend `PaymentSettingsAdminTests`)

**Interfaces:**
- Produces: `PaymentSettingsAdmin.changelist_view` redirects to `admin:registrations_paymentsettings_change` with `args=[1]` when the row exists, else to `admin:registrations_paymentsettings_add`. Task 4 links the sidebar to the changelist URL and relies on this redirect.

- [ ] **Step 1: Write the failing tests**

```python
def test_changelist_redirects_to_the_single_settings_form(self):
    PaymentSettings.objects.create()
    response = self.client.get(reverse("admin:registrations_paymentsettings_changelist"))
    self.assertRedirects(response, reverse("admin:registrations_paymentsettings_change", args=[1]))

def test_changelist_redirects_to_add_when_no_settings_exist(self):
    response = self.client.get(reverse("admin:registrations_paymentsettings_changelist"))
    self.assertRedirects(response, reverse("admin:registrations_paymentsettings_add"))
```

Log in as an organizer created with `call_command("bootstrap_organizers")` plus a staff account in the "Organizers" group.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest registrations/tests/test_payment_settings.py -v -k changelist`
Expected: FAIL (200 instead of 302).

- [ ] **Step 3: Override `changelist_view` to keep the existing permission check (`has_view_or_change_permission`, else `PermissionDenied`) and then redirect as above.**

- [ ] **Step 4: Run the payment settings tests**

Run: `uv run pytest registrations/tests/test_payment_settings.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add registrations/admin.py registrations/tests/test_payment_settings.py
git commit -m "feat(admin): open payment settings directly"
```

---

### Task 4: Job-based sidebar

**Files:**
- Create: `server/config/admin_navigation.py`
- Modify: `server/config/settings.py` (`UNFOLD["SIDEBAR"]`)
- Test: `server/config/tests/test_admin_navigation.py` (new)

**Interfaces:**
- Produces in `config/admin_navigation.py`:
  - `can_view(model: type[Model]) -> Callable[[HttpRequest], bool]`: returns a callback that is true when `admin.site.get_model_admin(model).has_module_permission(request)` and `has_view_permission(request)` are both true.
  - `is_superuser(request) -> bool`
  - `registrations_badge(request) -> int | None`: count of registrations with status `SUBMITTED` or `UNDER_REVIEW`; `None` when zero.
  - `REGISTRATIONS_TO_REVIEW_QUERY = {"status__in": "SUBMITTED,UNDER_REVIEW"}`, reused by Tasks 6 and 7.

Sidebar (settings, `show_all_applications: False`, `show_search: False`), each item with `link` = `reverse_lazy(...)` and `permission` = the dotted path of a callback:

| Group (collapsible) | Item | Link | Permission |
|---|---|---|---|
| Events | Tournaments | tournament changelist | `can_view(Tournament)` |
| Events | Registrations | registration changelist + `REGISTRATIONS_TO_REVIEW_QUERY`, badge `registrations_badge` | `can_view(Registration)` |
| Events | Competitions | competition changelist | `can_view(Competition)` |
| Settings | Payments | paymentsettings changelist | `can_view(PaymentSettings)` |
| Settings | Games | game changelist | `can_view(Game)` |
| Settings | Banks | bank changelist | `can_view(Bank)` |
| Records (collapsed by default) | Payment attempts, Payment intents, Institutions | their changelists | `can_view(<model>)` each |
| Access (collapsed by default) | Users, Groups | their changelists | `is_superuser` |

Unfold resolves `permission` from a dotted path, so expose module-level names, e.g. `can_view_tournament = can_view(Tournament)`. Pick icons from Material Symbols as Unfold expects.

- [ ] **Step 1: Write the failing tests**

```python
class SidebarTests(TestCase):
    # organizer: staff account in "Organizers" after call_command("bootstrap_organizers")
    def test_organizer_sees_event_and_settings_items_but_not_access(self):
        html = self.client.get(reverse("admin:index")).content.decode()
        for label in ("Tournaments", "Registrations", "Competitions", "Payments", "Games", "Banks"):
            self.assertIn(label, html)
        self.assertNotIn(reverse("admin:accounts_user_changelist"), html)
        self.assertNotIn(reverse("admin:auth_group_changelist"), html)

    def test_superuser_sees_access_items(self): ...
    def test_tournament_games_item_is_gone_but_url_still_works(self):
        # not linked from the sidebar; GET of its changelist still returns 200
    def test_badge_counts_submitted_and_under_review_only(self):
        # 1 SUBMITTED, 1 UNDER_REVIEW, 1 APPROVED -> registrations_badge(request) == 2
    def test_badge_is_none_when_nothing_waits(self):
        self.assertIsNone(registrations_badge(request))
    def test_registration_list_accepts_the_review_filter(self):
        url = reverse("admin:registrations_registration_changelist") + "?status__in=SUBMITTED,UNDER_REVIEW"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["cl"].result_count, 2)
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest config/tests/test_admin_navigation.py -v`
Expected: FAIL (import error for `config.admin_navigation`).

- [ ] **Step 3: Implement the module and the `SIDEBAR` setting.**

Django's admin allows `__in` lookups on a model's own fields from the URL. If `test_registration_list_accepts_the_review_filter` shows otherwise (400 or an unfiltered count), add a `SimpleListFilter` on `RegistrationAdmin` named `review` with value `waiting`, and change `REGISTRATIONS_TO_REVIEW_QUERY` to `{"review": "waiting"}`.

- [ ] **Step 4: Run the new tests and every existing admin permission test**

Run: `uv run pytest config tournaments/tests/test_admin_permissions.py registrations/tests/test_admin_actions.py competitions/tests/test_admin.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add config/admin_navigation.py config/settings.py config/tests/test_admin_navigation.py
git commit -m "feat(admin): sidebar organized by organizer jobs"
```

---

### Task 5: Division overview and next-step rule

**Files:**
- Create: `server/tournaments/overview.py`
- Test: `server/tournaments/tests/test_overview.py` (new)

**Interfaces:**
- Consumes: `bracket_state` (Task 2), `REGISTRATIONS_TO_REVIEW_QUERY` (Task 4).
- Produces:

```python
@dataclass(frozen=True)
class NextStep:
    label: str   # "Review registrations (3)" | "Create bracket" | "Open bracket"
    url: str

@dataclass(frozen=True)
class DivisionRow:
    division: TournamentGame
    window: str              # "Opens <date>" | "Open until <date>" | "Closed"
    to_review: int           # SUBMITTED + UNDER_REVIEW
    approved: int
    capacity: int | None
    bracket: str             # bracket_state(...)
    next_step: NextStep | None
    note: str                # "Registration opens <date>" when next_step is None and not yet open, else ""
    edit_url: str

def division_overview(tournaments: Iterable[Tournament], user, now: datetime) -> dict[int, list[DivisionRow]]:
    """Rows keyed by tournament id, divisions ordered by game name, in a fixed number of queries."""
```

Dates format with Django's `date` filter style used elsewhere in the admin (`DATETIME_FORMAT`); the builder picks the exact helper.

Next-step rule, first match wins:

| Condition | NextStep | Permission required |
|---|---|---|
| no competition and `to_review > 0` | `Review registrations ({to_review})` → registration changelist filtered by `tournament_game__id__exact=<id>` plus `REGISTRATIONS_TO_REVIEW_QUERY` | `registrations.view_registration` and organizer staff |
| no competition and `registration_opens_at <= now` | `Create bracket` → `admin:competitions_competition_create_for_division` args `[division.pk]` | `competitions.add_competition` and organizer staff |
| competition exists | `Open bracket` → `admin:competitions_competition_change` | `competitions.view_competition` and organizer staff |
| otherwise | `None`, `note = "Registration opens <date>"` | — |

If the user lacks the permission for the matching step, `next_step` is `None` (do not fall through to the next rule).

- [ ] **Step 1: Write the failing tests**

```python
def test_waiting_registrations_come_first(self): ...           # 2 SUBMITTED, window open -> "Review registrations (2)"
def test_create_bracket_once_window_opened_and_nothing_waits(self): ...
def test_open_bracket_when_competition_exists_even_with_waiting_registrations(self):
    # competition ended, 1 SUBMITTED -> bracket "Ended", next_step.label "Open bracket"
def test_not_open_yet_shows_note_and_no_button(self): ...
def test_missing_permission_hides_button_without_falling_through(self):
    # organizer lacking add_competition, window open, nothing waiting -> next_step is None
def test_counts_and_capacity(self): ...                       # approved / to_review / capacity values
def test_query_count_is_fixed(self):
    # build 1 tournament with 1 division, measure; add 3 more divisions with registrations and competitions; same count
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest tournaments/tests/test_overview.py -v`
Expected: FAIL (`ModuleNotFoundError: tournaments.overview`).

- [ ] **Step 3: Implement `division_overview`** with one divisions query annotated with `Count(..., filter=Q(...))` for `to_review` and `approved`, `select_related("game", "competition")` and `prefetch_related("competition__stages")`. A missing competition raises `ObjectDoesNotExist` on access; treat it as `None`.

- [ ] **Step 4: Run them**

Run: `uv run pytest tournaments/tests/test_overview.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tournaments/overview.py tournaments/tests/test_overview.py
git commit -m "feat(admin): compute each division's state and next step"
```

---

### Task 6: Event overview panel on the tournament page

**Files:**
- Create: `server/tournaments/templates/admin/tournaments/tournament/overview.html`
- Modify: `server/tournaments/admin.py` (`TournamentAdmin`)
- Test: `server/tournaments/tests/test_admin_navigation.py` (extend)

**Interfaces:**
- Consumes: `division_overview` (Task 5).
- Produces: `TournamentAdmin.change_form_before_template = "admin/tournaments/tournament/overview.html"`; `TournamentAdmin.change_view` adds `division_rows: list[DivisionRow]` to `extra_context` for saved tournaments only.

The panel is a table, one row per division: game, window, "to review / approved / capacity", bracket state, next-step button (primary style) or note, and an "Edit division" link (`admin:tournaments_tournamentgame_change`, shown only with `change_tournamentgame` permission). With no divisions it says "No divisions yet. Add one below." Use Unfold's table and button classes so it matches the rest of the admin.

- [ ] **Step 1: Write the failing tests**

```python
def test_change_page_shows_division_row_and_next_step(self):
    response = self.client.get(reverse("admin:tournaments_tournament_change", args=[t.pk]))
    self.assertContains(response, "Create bracket")
    self.assertContains(response, reverse("admin:competitions_competition_create_for_division", args=[division.pk]))

def test_add_page_has_no_overview(self):
    response = self.client.get(reverse("admin:tournaments_tournament_add"))
    self.assertNotIn("division_rows", response.context)

def test_tournament_without_divisions_shows_empty_state(self): ...
def test_organizer_without_add_competition_sees_state_not_button(self): ...
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest tournaments/tests/test_admin_navigation.py -v`
Expected: the four new tests FAIL.

- [ ] **Step 3: Add the template, set `change_form_before_template`, and pass rows from `change_view` (`division_overview([obj], request.user, timezone.now())[obj.pk]`).**

- [ ] **Step 4: Run tournament tests**

Run: `uv run pytest tournaments -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tournaments
git commit -m "feat(admin): event overview on the tournament page"
```

---

### Task 7: Home page

**Files:**
- Create: `server/config/dashboard.py`
- Create: `server/config/templates/admin/organizer_index.html`
- Modify: `server/config/settings.py` (`UNFOLD["DASHBOARD_CALLBACK"] = "config.dashboard.dashboard_callback"`)
- Modify: `server/config/apps.py` (`ready`: `admin.site.index_template = "admin/organizer_index.html"`)
- Test: `server/config/tests/test_dashboard.py` (new)

**Interfaces:**
- Consumes: `division_overview` (Task 5), `REGISTRATIONS_TO_REVIEW_QUERY` and `can_view` (Task 4), `RegistrationAdmin._approval_needs_payment` rule (as a query, below).
- Produces: `dashboard_callback(request, context) -> dict` adding:
  - `attention: list[dict]` with `label`, `count`, `url`, only for items the user may view and only when `count > 0`:
    - "New registrations to review": status `SUBMITTED`
    - "Under review, waiting on payment": status `UNDER_REVIEW`, `fee_amount_snapshot > 0`, and no `PaymentAttempt` with status `VERIFIED` (`~Exists(...)`)
    - "Under review, ready to decide": the remaining `UNDER_REVIEW`
  - `events: list[tuple[Tournament, list[DivisionRow]]]`: tournaments with `ends_at` null or `>= now`, ordered by `starts_at` (nulls last) then name; empty if the user cannot view tournaments.
  - `build_steps: list[dict]` with `label`, `url` (or `None` when no permission): "Add the game" → game changelist, "Create the tournament and its divisions" → tournament add, "Review registrations" → registration changelist, "Create the bracket" → competition changelist.

The template extends `admin/index.html` (Unfold), replaces `{% block content %}` with three sections in this order: Needs attention, Current and upcoming events (each tournament links to its change page and lists `division.game` + `bracket` per row), Build a new event. Empty attention shows "Nothing needs attention right now."

The "waiting on payment" count uses the database equivalent of `_approval_needs_payment`; the waiting-on-payment link filters the registration list by `status__exact=UNDER_REVIEW` only (the list cannot filter by payment state yet; registration review is project 3).

- [ ] **Step 1: Write the failing tests**

```python
def test_attention_splits_under_review_by_payment(self):
    # UNDER_REVIEW paid fee w/o verified attempt; UNDER_REVIEW free; SUBMITTED
    ctx = self.client.get(reverse("admin:index")).context
    counts = {item["label"]: item["count"] for item in ctx["attention"]}
    self.assertEqual(counts, {
        "New registrations to review": 1,
        "Under review, waiting on payment": 1,
        "Under review, ready to decide": 1,
    })

def test_verified_payment_counts_as_ready(self): ...
def test_ended_tournaments_are_not_listed(self): ...
def test_index_renders_sections_and_empty_state(self):
    self.assertContains(response, "Nothing needs attention right now.")
def test_staff_without_organizer_membership_sees_no_counts(self): ...
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest config/tests/test_dashboard.py -v`
Expected: FAIL (import error / missing context keys).

- [ ] **Step 3: Implement `dashboard_callback`, the template and the settings/app wiring.**

- [ ] **Step 4: Run the whole server suite**

Run: `uv run pytest -q && uv run python manage.py check`
Expected: PASS; no system check issues.

- [ ] **Step 5: Commit**

```bash
git add config
git commit -m "feat(admin): organizer home page"
```

---

### Task 8: Check it in the browser

- [ ] **Step 1:** With `mise run dev` running and seed data loaded (`uv run python manage.py seed_dev_data`), sign in as the seeded organizer and as a superuser. Confirm: sidebar groups and badge; Settings → Payments opens the form; `/admin/` shows the three sections; the "USEC Development Open" tournament page lists four divisions with the expected buttons; "USEC Synthetic Multi-stage" shows a named stage state.
- [ ] **Step 2:** Fix anything found, with a test where the problem was logic, then commit.
