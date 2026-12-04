# Registration Review Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Open the registration detail page on a review panel (roster with real names, student IDs and schools; payment proof beside it), collapse everything else, and trim the registration list.

**Architecture:** Follow `TournamentAdmin`'s existing pattern (`server/tournaments/admin.py:86-98`): `change_form_before_template` renders a panel above the standard form, and `change_view` passes the panel's data as `extra_context`. All changes stay in `RegistrationAdmin`; decision actions, services and permissions are untouched.

**Tech Stack:** Django admin with django-unfold 0.102, Django templates (Unfold `card` component, Tailwind classes), pytest-django.

**Spec:** `docs/superpowers/specs/2026-12-04-registration-review-design.md`

## Global Constraints

- No change to statuses, decision steps, confirmation pages, permissions, or `start_review` / `approve_registration` / `reject_registration`.
- Nothing an organizer can see today is lost: collapsed is fine, gone is not (the payment record stays one click away).
- Payment evidence (attempt status, proof, transfer content, payment-record link) shows only to users with `registrations.view_paymentattempt`, as the payment inline does today.
- A missing value shows "—".
- The page must not add a query per roster member.

## Review Focus

1. Organizer without `view_paymentattempt` → panel shows the fee but no proof, attempt status, transfer content or record link (test in Task 1).
2. Registration with a fee but no `PaymentIntent` and no attempt → "No payment proof yet", no error (test in Task 1).
3. Several payment attempts (an old rejected one, a newer pending one) → the panel shows the newest (test in Task 1).
4. Player with only a gamer tag (no names, no DOB, no student ID) or a typed school instead of a catalogue institution → "—" for missing values, typed school shown (test in Task 1).
5. Bigger roster → same number of queries (test in Task 1).

---

### Task 1: Review panel on the detail page

**Files:**
- Create: `server/registrations/templates/admin/registrations/registration/review_panel.html`
- Modify: `server/registrations/admin.py` (`RegistrationAdmin`, `RegistrationStatusEventInline`)
- Test: `server/registrations/tests/test_admin_review_panel.py` (new), `server/registrations/tests/test_admin_actions.py` (only if an existing assertion breaks)

**Interfaces:**
- Produces: `RegistrationAdmin.review_panel(self, request, registration: Registration) -> dict` with keys
  - `"members"`: the registration's `RegistrationMember`s in `display_order`, with `institution` loaded
  - `"responsible"`: `f"{registration.get_submitter_role_display()} {self.responsible_name(registration)}"`
  - `"payment"`: `None` when `fee_amount_snapshot <= 0`; otherwise a dict `{"fee": Decimal, "currency": str, "visible": bool, "attempt": PaymentAttempt | None, "proof": str, "transfer_content": str, "record_url": str | None}`. When `visible` is false, every key after `"visible"` is empty or `None`.
- Template context name: `review` (set in `change_view` as `extra_context["review"]`).

- [ ] **Step 1: Write the failing tests** in `test_admin_review_panel.py`. Reuse the setup shape of `RegistrationDecisionUiTests` (`test_admin_actions.py:145-176`: staff user in an "Organizers" group with `view_registration` + `change_registration`, `force_login`), but with a paid division (`fee_amount_snapshot="50000.00"`). Use `payment_image()` from `registrations.tests.images` for proofs.

```python
def test_panel_shows_roster_identity(self):
    # members: captain "Nguyen"/"Lan", DOB 2004-03-01, student_id "21120001",
    #   institution=Institution(label="Trường ĐH KHTN"), gamer tag "lan#1";
    #   second member: only gamer_tag_snapshot="solo#2", school_snapshot="Typed School"
    detail = self.client.get(change_url)
    self.assertContains(detail, 'id="registration-review"')
    for text in ("Nguyen Lan", "21120001", "Trường ĐH KHTN", "lan#1", "Typed School", "solo#2"):
        self.assertContains(detail, text)
    self.assertContains(detail, "—")  # second member's missing name / DOB / student ID

def test_panel_shows_newest_payment_attempt_to_payment_viewers(self):
    # grant view_paymentattempt; old attempt status=REJECTED, newer PENDING with proof;
    # PaymentIntent(transfer_content="USEC ALP 123", reference="TNMT00000001")
    detail = self.client.get(change_url)
    self.assertContains(detail, f'<img src="{newer.proof_file.url}"')
    self.assertContains(detail, "USEC ALP 123")
    self.assertContains(detail, "Pending")
    self.assertContains(detail, reverse("admin:registrations_paymentattempt_change", args=[newer.pk]))
    self.assertNotContains(detail, older.proof_file.url)

def test_panel_hides_payment_evidence_without_payment_permission(self):
    # same data as above, no view_paymentattempt
    detail = self.client.get(change_url)
    self.assertContains(detail, "50,000")  # fee still shown
    self.assertNotContains(detail, newer.proof_file.url)
    self.assertNotContains(detail, "USEC ALP 123")
    self.assertNotContains(detail, reverse("admin:registrations_paymentattempt_change", args=[newer.pk]))

def test_panel_without_attempt_or_intent(self):
    # paid registration, view_paymentattempt granted, no attempt, no intent
    self.assertContains(self.client.get(change_url), "No payment proof yet")

def test_panel_for_free_registration(self):
    # fee_amount_snapshot=0
    self.assertContains(self.client.get(change_url), "No fee")

def test_panel_query_count_does_not_grow_with_roster(self):
    # count queries for GET change_url with 1 member, then add 4 more and count again
    self.assertEqual(count_with_one, count_with_five)  # use CaptureQueriesContext

def test_view_only_organizer_sees_panel_without_decisions(self):
    # group has view_registration only
    detail = self.client.get(change_url)
    self.assertContains(detail, 'id="registration-review"')
    self.assertNotContains(detail, reverse("admin:registrations_registration_start_review_detail", args=[pk]))

def test_detail_keeps_collapsed_sections_and_drops_roster_and_payment_inlines(self):
    detail = self.client.get(change_url)
    self.assertContains(detail, "Private contact")
    self.assertNotContains(detail, "Roster (captain marked)")
    admin = RegistrationAdmin(Registration, AdminSite())
    self.assertEqual(admin.inlines, (RegistrationStatusEventInline,))
    self.assertTrue(all("collapse" in opts.get("classes", ()) for _, opts in admin.fieldsets))
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd server && uv run pytest registrations/tests/test_admin_review_panel.py -q`
Expected: FAIL (no `registration-review` element, roster inline still present).

- [ ] **Step 3: Implement**
  - `RegistrationAdmin.change_form_before_template = "admin/registrations/registration/review_panel.html"`.
  - `review_panel(request, registration)` per Interfaces. Newest attempt: max by `(created_at, pk)` over the prefetched `payment_attempts`. `visible = request.user.has_perm("registrations.view_paymentattempt")`. `proof` = `payment_proof_preview(attempt)` when an attempt exists. `transfer_content` from `registration.payment_intent` when it exists (reverse one-to-one; catch `PaymentIntent.DoesNotExist`). `record_url` = the payment attempt's admin change URL.
  - `change_view`: like `TournamentAdmin.change_view`, fetch with `self.get_object`, and when it exists and `has_view_or_change_permission` passes, set `extra_context["review"] = self.review_panel(request, obj)`.
  - `get_queryset`: prefetch `members__institution`, select `tournament_game__tournament`, `tournament_game__game`, `payment_intent` (keep the `payment_attempts` prefetch).
  - Add `"classes": ("collapse",)` to every fieldset; `inlines = (RegistrationStatusEventInline,)`; `RegistrationStatusEventInline.collapsible = True`. Keep `RegistrationMemberInline` and `PaymentAttemptInline` classes only if still referenced elsewhere; otherwise delete them (check with grep).
  - Template: guard on `{% if review %}`; root element `id="registration-review"`; Unfold `card` component like `tournaments/templates/admin/tournaments/tournament/overview.html`. Header: team name `[tag]`, `original.tournament_game`, status display, `submitted_at`, `review.responsible`, phone. Two columns (`lg:grid-cols-3`, roster spanning 2): roster entries with ★ for captain, `member` (its `__str__` is the real name, falling back to the gamer tag), `date_of_birth_snapshot|date:"d/m/Y"|default:"—"`, `student_id_snapshot|default:"—"`, `member.institution.label|default:member.school_snapshot|default:"—"`, gamer tag, `get_roster_role_display`. Payment column per Interfaces, fee formatted with `intcomma` (`django.contrib.humanize` must be in `INSTALLED_APPS`; if it is not, format in `review_panel` instead), `proof` output as already-safe HTML.

- [ ] **Step 4: Run the registrations suite**

Run: `cd server && uv run pytest registrations -q`
Expected: PASS. If an existing `test_admin_actions.py` assertion depended on a removed inline, update it to read the same data from the panel; do not drop it.

- [ ] **Step 5: Commit** — `feat(registrations): review panel on the registration detail page`

### Task 2: Trim the registration list

**Files:**
- Modify: `server/registrations/admin.py` (`RegistrationAdmin.list_display`)
- Test: `server/registrations/tests/test_admin_review_panel.py`

**Interfaces:**
- Consumes: none from Task 1.

- [ ] **Step 1: Write the failing test**

```python
def test_list_keeps_review_columns_only(self):
    request = RequestFactory().get("/admin/"); request.user = self.actor
    columns = [getattr(c, "__name__", c) for c in RegistrationAdmin(Registration, AdminSite()).get_list_display(request)]
    self.assertEqual(columns, ["id", "tournament_game", "team_name", "responsible_name",
                               "contact_phone_snapshot", "status", "submitted_at", "decision_links"])
```

- [ ] **Step 2: Run to verify it fails** — `cd server && uv run pytest registrations/tests/test_admin_review_panel.py -q -k list` → FAIL (`submitted_by`, `team_tag`, `submitter_role` present).
- [ ] **Step 3: Implement** — remove `submitted_by`, `team_tag`, `submitter_role` from `list_display`. Keep `list_select_related` valid (drop `submitted_by` from it). Search fields and filters unchanged.
- [ ] **Step 4: Run** `cd server && uv run pytest registrations config tournaments -q` → PASS.
- [ ] **Step 5: Commit** — `feat(registrations): drop columns the review list does not use`

### Task 3: Browser check and full run

**Files:** none unless the check finds a defect (then a failing test first).

- [ ] **Step 1:** With dev servers running, sign in as an organizer, open a paid registration under review with a 5-player roster and a proof image: panel on top, roster and proof side by side, decision buttons present, sections collapsed below and expandable. Open a free one: "No fee". Repeat as an organizer without payment view permission: no proof. Check the list's columns.
- [ ] **Step 2:** `cd server && uv run pytest -q && uv run ruff check . && uv run ruff format --check . && uv run python manage.py makemigrations --check --dry-run`
Expected: all pass, "No changes detected".
- [ ] **Step 3:** Commit any fixes.
