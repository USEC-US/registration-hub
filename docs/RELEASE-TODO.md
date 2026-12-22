# Release Readiness TODO

Updated: 2026-12-22.

This checklist tracks the remaining work to take the project from the completed
feature/security baseline (Phases 1–6 and PR #22 security hardening) to
**internal club use** and **external public production**. It consolidates the
open items from Phases 7–10 in [TODO.md](TODO.md).

## Agreed decisions

- **Compose layout:** Reuse [compose.staging.yaml](../compose.staging.yaml) as
  the production baseline, dropping the `reset` service and parameterizing the
  domain.
- **In-container scheduler:** Keep scheduled jobs inside the `api` container via
  [docker-scripts/registration-hub.sh](../docker-scripts/registration-hub.sh)
  rather than adding a separate scheduler container.
- **Real bank QR check:** Already verified against two real bank accounts.
- **Authentication:** Replace custom email/password auth with Authentik SSO
  (OIDC) before public launch; keep guest registration auth-free.
- **Concurrency:** Stay on a single Uvicorn worker (no Redis required for
  Channels or throttles while single-worker).
- **Order of work:** Validate features via usability testing before layering on
  Authentik OIDC and SePay.

---

## Stage 1: Internal launch prep (1–2 days)

- [x] **Create production Compose file:**
  [compose.production.yaml](../compose.production.yaml), set up through `.env`. See
  [production deployment](deployment/production.md).
- [x] **Burn scheduler loop into the `api` entrypoint:** Update
  [docker-scripts/registration-hub.sh](../docker-scripts/registration-hub.sh)
  (`api` case) to run `expire_unpaid_registrations` every 60s and `sync_banks`
  every 24h in the background, gated by `ENABLE_SCHEDULER=true` (default). Trap
  `TERM`/`INT` so both `uvicorn` and the loop stop cleanly, and exit the
  container if `uvicorn` crashes.
- [x] **Serve public tournament media in `DEBUG=False`:** Update
  [swag.subdomain.conf](../swag.subdomain.conf) (and production proxy config) so
  `/media/tournaments/` cover images are served instead of 404ing, while
  keeping `/media/payment-proofs/` strictly routed to Django.
- [x] **Automate backups:** The production `backup` service saves PostgreSQL and
  the `registration-media` volume daily. A full backup, wipe, and restore passed
  locally on seeded data.
- [ ] **Finish backups on the server:** Run the
  [restore drill](deployment/production.md#restore-drill) there and copy backups to
  another machine, before accepting real registrations.
- [x] **Run full-stack browser suite:** Execute all Django-backed Playwright
  tests in [web/e2e/django](../web/e2e/django) alongside backend and frontend CI
  checks.

## Stage 2: Usability testing and stabilization (3–5 days)

- [ ] **Responsive and accessibility pass:** Check participant and organizer
  workflows on narrow mobile viewports and desktop screens (forms, payment QR
  stage, brackets, TFT standings, Django Unfold admin).
- [ ] **Participant usability sessions (3–5 players):** Test guest vs signed-in
  registration, captain vs manager submission, solo/TFT registration, VietQR
  payment + proof upload, saved guest return access, and live bracket/TFT
  updates.
- [ ] **Organizer usability sessions (2–3 staff):** Test tournament and division
  setup, combined registration/payment approval and rejection, seeding and
  publishing (SE, DE, RR, Swiss, TFT), score entry, and post-publish
  corrections.
- [ ] **Triage and close blockers:** Separate launch blockers from post-launch
  improvements, fix critical workflow/UX/data-loss issues, and add regression
  tests.
- [ ] **Review shared-IP payment-proof limit:** Confirm whether the `30/hour/IP`
  payment-proof upload throttle (`server/registrations/private_views.py`) is
  safe for campus NAT / on-site registration booths.

### Exit gate — Internal ready

Club staff can run a real internal tournament end-to-end on the production
deployment (without weekly demo wipes) with working cover images, scheduled
expiry/bank refresh, tested backups, and zero critical usability, privacy, or
permission blockers.

---

## Stage 3: Authentik SSO (OIDC) cutover (2–3 days)

- [ ] **Link accounts via immutable OIDC subject:** Add a unique `oidc_sub`
  field to `accounts.User` ([server/accounts/models.py](../server/accounts/models.py))
  so existing `institution`, `student_id`, registrations, and audit history stay
  intact.
- [ ] **Align staff `student_id` validation:** Decide whether Authentik maps a
  `student_id` claim for club staff or whether `User.clean()` should relax the
  staff `student_id` requirement.
- [ ] **Wire OIDC for frontend and Django Admin:** Configure Authentik
  Authorization Code + PKCE login/logout for SvelteKit and `/admin/`, mapping
  Authentik groups to Django staff/organizer permissions.
- [ ] **Update realtime WebSocket auth:** Align
  [server/realtime/consumers.py](../server/realtime/consumers.py) authentication
  with the OIDC/session token model.
- [ ] **Retire custom password auth:** Remove custom password registration,
  login, and refresh endpoints; confirm guest registration still works without
  signing in.
- [ ] **Update auth test suite:** Update backend, frontend, and Playwright e2e
  tests to cover OIDC sign-in, logout, expired sessions, and organizer group
  mapping.

## Stage 4: SePay integration (3–5 days)

- [ ] **Confirm SePay contracts:** Verify current SePay API, webhook
  authentication, sandbox behavior, and reconciliation rules.
- [ ] **Add provider payment attempts:** Record SePay payment attempts without
  removing manual payment proof upload as a fallback.
- [ ] **Implement idempotent webhook handling:** Verify webhook authenticity and
  handle duplicate, delayed, underpaid, overpaid, mismatched, and malformed
  events safely.
- [ ] **Build organizer reconciliation view:** Surface unresolved, partial, or
  unmatched transfers in Django Admin while preserving manual correction tools.
- [ ] **Preserve manual eligibility review:** Ensure verified payment marks
  payment status only and never auto-approves tournament eligibility.
- [ ] **Test failure and recovery paths:** Add automated tests covering
  duplicate webhooks, late transfers after hold expiry, amount mismatches, and
  reconciliation recovery.

## Stage 5: External production hardening (1–2 days)

- [ ] **Production domain and secrets:** Configure final domain, HTTPS,
  `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, and
  live Cloudflare Turnstile keys with `TURNSTILE_ALLOWED_HOSTNAMES` enforced.
- [ ] **Edge and origin rate limits:** Apply Cloudflare WAF and NGINX
  `limit_req` rules to sensitive POST endpoints per
  [security-rate-limits.md](deployment/security-rate-limits.md).
- [ ] **Observability:** Add a lightweight health-check endpoint, centralized
  log collection, error reporting, and downtime/failure alerts.
- [ ] **Runbooks:** Write short organizer operating instructions and an
  incident/rollback runbook (including DB migration rollback constraints).
- [ ] **Final review and gradual rollout:** Run a final security, privacy, and
  smoke-test pass, then open to external participants gradually.

### Exit gate — External ready

Public tournaments run on the production domain with Authentik SSO, automated
SePay matching plus manual fallback, edge rate limiting, verified backups,
monitoring, and tested rollback procedures.
