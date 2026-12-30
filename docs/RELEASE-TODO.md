# Release Readiness TODO

Updated: 2026-12-29.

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
- **Usability testing:** No testers or tournaments are available this semester, so the
  first real event in production replaces the planned sessions. Keep it free or small.
- **Order of work:** Rollback runbook, persistent logs, phone and bank payment check,
  refactors, final audit, first small event, then SePay with its own short audit.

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
- [x] **Finish backups on the server:** The
  [restore drill](deployment/production.md#restore-drill) passed on 2026-12-23, and
  backups are copied to another machine.
- [x] **Run full-stack browser suite:** Execute all Django-backed Playwright
  tests in [web/e2e/django](../web/e2e/django) alongside backend and frontend CI
  checks.

## Stage 2: Usability testing and stabilization (3–5 days)

- [ ] **Responsive and accessibility pass:** Check participant and organizer
  workflows on narrow mobile viewports and desktop screens (forms, payment QR
  stage, brackets, TFT standings, Django Unfold admin).
- [ ] **Phone and bank payment check:** On a real phone, register, pay a small amount
  through a real bank app, upload the proof, and approve it. Do this before accepting
  paid registrations.
- [ ] **First real event (replaces the usability sessions):** Run one small event in
  production and collect feedback from players and organizers through the feedback form.
  Cover registration, payment proof, approval, seeding, score entry and corrections.
  Keep a separate copy of the scores as a fallback. The TFT flow already passes an
  automated 16-player event ([tft.spec.ts](../web/e2e/django/tft.spec.ts)).
- [ ] **Triage and close blockers:** Separate launch blockers from post-launch
  improvements, fix critical workflow/UX/data-loss issues, and add regression
  tests.
- [x] **Review shared-IP payment-proof limit:** Raised campus-NAT limits across
  NGINX (`5r/s`, burst `100`), private sessions/proofs (`1200/hour` and
  `300/hour`, isolated per user when signed in), guest submits (`600/hour`),
  institution search (`600/minute`), and unpaid holds (`25/IP/division`).

### Exit gate — Internal ready

Club staff can run a real internal tournament end-to-end on the production
deployment (without weekly demo wipes) with working cover images, scheduled
expiry/bank refresh, tested backups, and zero critical usability, privacy, or
permission blockers.

---

## Stage 3: Authentik SSO (OIDC) cutover (2–3 days)

- [x] **Link accounts via immutable OIDC subject:** `django-allauth` stores the
  subject. Existing accounts are connected by signing in to both, never by email.
- [x] **Align staff `student_id` validation:** `student_id` is now optional for
  everyone.
- [x] **Django Admin sign-in:** Organizers sign in with Authentik, and the
  `USEC Organizers` group controls access. See
  [production deployment](deployment/production.md#sign-in-with-authentik).
- [x] **Website sign-in:** The website signs in and out through Authentik and uses
  Django's session cookie. It no longer keeps tokens in the browser.
- [x] **Update realtime WebSocket auth:** Private topics use the session cookie, and
  the session is checked again before each update.
- [x] **Retire custom password auth:** Remove custom password registration,
  login, and refresh endpoints; confirm guest registration still works without
  signing in.
- [x] **Update auth test suite:** Backend (`server/accounts/tests/test_authentik.py`),
  frontend (`web/src/routes/auth-pages.svelte.spec.ts`,
  `web/src/lib/states/auth-state.test.ts`), and full-stack Playwright e2e
  (`web/e2e/django/auth.spec.ts` against loopback OIDC in `server/e2e/oidc.py`)
  cover OIDC sign-in, logout, expired sessions, and organizer group mapping.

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

- [x] **Production domain and secrets:** `giaidau.hcmusec.com` serves HTTPS with a live
  Turnstile site key. DNS, redirect, certificate, TLS versions and headers were checked
  from outside on 2026-12-29.
- [ ] **Clean up proxy response headers:** SWAG adds its own
  `Access-Control-Allow-Origin` to every response. Remove it, because Django already
  sends the right one. Also send `Strict-Transport-Security` on error responses.
- [ ] **Accept production traffic only through Cloudflare:** Make the origin refuse other
  requests for the production hostname, so the Cloudflare rules always apply.
- [x] **Edge and origin rate limits:** Cloudflare WAF and NGINX `limit_req` rules cover
  the sensitive POST endpoints in
  [security-rate-limits.md](deployment/security-rate-limits.md).
- [ ] **Tune Turnstile and Cloudflare rules:** Watch `429` responses and failed Turnstile
  checks during the first real event, especially from campus networks.
- [x] **Health check and alert hooks:** `/api/health/`, job pings and Discord error
  alerts. See [Monitoring](deployment/production.md#monitoring).
- [x] **Set up the uptime monitor.**
- [ ] **Persistent logs:** Built: container logs go to the systemd journal, and sign-ins and
  submissions to the activity log. Left: deploy it and set the journal's size limit.
- [ ] **Centralized logs:** Built: Loki, Grafana and Alloy. Left: set them up with
  [logging.md](deployment/logging.md), including source ports from Cloudflare, and run the
  one-hour outage drill. Metrics and traces can come later.
- [ ] **Offsite backups:** Set up [BorgBackup](deployment/offsite-backup.md) to the logging
  server and try a restore.
- [x] **Incident and rollback runbook:** [incident-rollback.md](deployment/incident-rollback.md)
  and the zero-write-loss [upgrade checklist](deployment/production.md#upgrade) cover
  Tier 1 and Tier 2 rollbacks, DB migration rollback constraints, and post-outage
  unpaid hold extension; rehearsed end-to-end in a local Compose drill.
- [ ] **Organizer operating instructions:** Write short operating instructions for
  organizers.
- [ ] **Final review and gradual rollout:** After the planned refactors, run a final
  security, privacy, and smoke-test pass, then open to external participants gradually.

### Exit gate — External ready

Public tournaments run on the production domain with Authentik SSO, automated
SePay matching plus manual fallback, edge rate limiting, verified backups,
monitoring, and tested rollback procedures.
