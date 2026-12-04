# Registration Review Page Design

Date: 2026-12-04
Status: Approved

## Intent

Project 3 of 3 in the organizer workflow redesign (project 1, navigation, shipped
in PR #10; project 2, match-day results, in PR #11). The review flow itself is
fine; the registration pages bury what organizers actually check. On each
registration they check the **roster, student IDs and real names**, and for now
the **payment proof by hand** (automatic checking through SePay is not built).
This change puts those first on the detail page and trims the list, so the
screen shows less and the important data leads.

## Goals

- The registration detail page opens on a review panel: the roster with real
  names, dates of birth, student IDs and schools, and the payment proof beside it.
- Everything else on the detail page stays available but collapsed.
- The registration list drops columns organizers do not review by.

## Non-goals

- Any change to statuses, decision steps, confirmation pages, permissions or
  the commands behind them (`start_review`, `approve_registration`,
  `reject_registration`).
- Reviewing from the list (expandable rows), automatic payment checking (SePay),
  CSV export, phone layouts.

## Anti-goals

- Hiding data an organizer can see today. Collapsed is fine; gone is not.
- A second page per registration that has to be kept in step with the first.

## Approaches

1. **Review panel on the existing detail page (chosen).** Unfold's
   `change_form_before_template` renders our block above the standard form;
   the standard sections collapse below it. One template plus admin changes;
   URLs, actions and decision rules stay put.
2. Separate review page with its own URL, like the Results tab. Full layout
   control, but two pages for one registration with duplicated permission
   checks and links. Rejected: more to maintain for no gain over 1.
3. Only rearrange the stock admin (collapse sections, fewer roster columns,
   move payment up). Smallest, but the roster stays a wide table, the proof
   cannot sit beside it, and it would not feel simpler. Rejected.

The user chose 1, and the detail page (not the list) as the review surface.

## Design

### Review panel (top of the detail page)

```
Team Alpha [ALP] · HCMC Open – Valorant · Under review · submitted 3 Dec 14:05
Captain Nguyễn Văn A · 0901234567

┌ Roster ──────────────────────────────────────┐ ┌ Payment ─────────────┐
│ ★ Nguyễn Văn A · 01/03/2004 · MSSV 21120001  │ │ 500,000 VND · Pending│
│   HCMUS · "aaa" · Main                       │ │ Transfer: USEC ALP…  │
│   Trần Thị B · …                             │ │ [proof image]        │
└──────────────────────────────────────────────┘ └──────────────────────┘
```

- **Header:** team name and tag, division (tournament – game), status,
  submitted time, responsible person and phone (the same rule as today's
  "Responsible person" column, including "Manager" when a manager submitted).
- **Roster:** one compact entry per player in display order: captain mark, real
  name (last + first), date of birth, student ID, school (catalogue institution
  name, else the typed school), gamer tag, main or substitute. A missing value
  shows "—".
- **Payment:** when the fee is 0, "No fee". Otherwise the fee, the latest
  payment attempt's status, the transfer content the player was told to use,
  and the proof via the existing `payment_proof_preview` (image inline,
  download link for other formats). No attempt yet: "No payment proof yet".
  A link opens the full payment record.
- The decision buttons stay where they are today (Unfold's detail actions),
  shown under the same rules.

### Below the panel

- The existing fieldsets (Registration, Private contact, Payment, Timestamps)
  stay, collapsed.
- The roster and payment inlines are removed: the panel replaces them, and the
  payment record stays one click away. Status history stays as a collapsible
  inline.

### List

- Drop the ID, account email (`submitted_by`), tag and role columns. Show team
  first, then division, responsible person, phone, status, submitted time and
  the decision links. Search and filters are unchanged.
- The team name links to the registration, and clicking anywhere else in the
  row opens it too (links, buttons and the selection checkbox keep their own
  clicks). Added on the user's request after the first review.

### Tests

- Update the admin tests that read the removed columns or inlines.
- New tests: the panel shows real names, student IDs and schools; the no-fee
  and no-proof cases; a view-only organizer sees the panel but no decision
  buttons; private data stays organizer-only, as today.

## Left to the builder

Exact styling within Unfold's Tailwind classes, the date format (match the
admin's existing one), and query shape (the page must not add a query per
roster member).
