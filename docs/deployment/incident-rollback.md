# Incident and rollback runbook

First-response and recovery steps for production (`compose.production.yaml`). Use
this guide together with [production deployment](production.md).

## Before touching containers

- Pause Uptime Kuma monitors before deliberate stops. The `expire_unpaid_registrations`
  push monitor alerts after 5 minutes without pings.
- Logs stay in the systemd journal when a container is replaced, until its size limit
  removes the oldest. `docker compose logs` shows only the current container, so read
  the journal instead (change `api` to `web`, `db` or `backup` as needed):

  ```sh
  sudo journalctl COM_DOCKER_COMPOSE_PROJECT=registration-hub-production \
      COM_DOCKER_COMPOSE_SERVICE=api --since "2 hours ago"
  ```

- Keep the upgrade record `(PREV_IMAGE, STAMP, TIER)` created during
  [`production.md#upgrade`](production.md#upgrade).

## Playbook 1: Bad deploy or release rollback

Choose the rollback tier from the upgrade record `(PREV_IMAGE, STAMP, TIER)`.

- Never run `migrate --check --plan` with `PREV_IMAGE` after an upgrade to guess the
  tier.
- Never run reverse Django migrations (`manage.py migrate <app> <prev>`) in
  production.
- Never boot an older image against a forward-migrated database. Django's
  `MigrationLoader.check_consistent_history` silently ignores applied rows in
  `django_migrations` that are absent on disk in an older image, so `--check` and
  `migrate --noinput` exit `0` even after a Tier 2 deploy and Uvicorn boots old code
  against an incompatible schema.

### If TIER was not recorded

1. Compare `django_migrations` in Vietnam time (`Asia/Ho_Chi_Minh`, matching `$STAMP`
   from `backup`, because `db` defaults to UTC):

   ```sh
   docker compose exec db psql -U registration -d registration -c \
     "SELECT max(applied) AT TIME ZONE 'Asia/Ho_Chi_Minh' FROM django_migrations;"
   ```

   A timestamp later than `$STAMP` means **Tier 2**.
2. Check the `api` lines in the journal **since the upgrade** (`--since` with the upgrade
   time, not earlier). Any `Applying ...` line means
   **Tier 2**, even if subsequent restarts appended `No migrations to apply.` lines
   afterward.
3. If still unsure, treat the deploy as **Tier 2**.

### Tier 1 rollback (no migrations ran)

1. Pause Uptime Kuma monitors.
2. Restore `PREV_IMAGE` as `REGISTRATION_IMAGE` in `.env`.
3. If `api` was down or crash-looping while the bad release ran, stop `web` and `api`
   first and run
   [Post-outage unpaid hold extension](#post-outage-unpaid-hold-extension), passing the
   downtime minutes as `OUTAGE_MINUTES`:

   ```sh
   docker compose stop web api
   ```

4. Roll back the app services, wait for `/api/health/` to return `200`, and re-sync
   organizer permissions:

   ```sh
   docker compose up -d web api backup
   ```

   Once `/api/health/` returns `200`:

   ```sh
   docker compose exec api registration-hub manage bootstrap_organizers
   ```

5. Resume Uptime Kuma monitors.

### Tier 2 rollback (migrations ran)

Prefer a small forward-fix image when faster and safer. Otherwise restore the
pre-upgrade backup `$STAMP`:

1. Pause Uptime Kuma monitors.
2. **Stop `web`, `api`, and `backup` first** so no writes slip past the incident
   snapshot and no scheduled backup overwrites `BACKUP_DIR`:

   ```sh
   docker compose stop web api backup
   ```

3. Capture the broken state outside `BACKUP_DIR` using
   [`backup.sh`](../../docker-scripts/backup.sh)'s `BACKUP_TARGET_DIR`:

   ```sh
   sudo install -d -m 0700 /srv/incident
   docker compose run --rm -v /srv/incident:/incident \
     -e BACKUP_TARGET_DIR=/incident backup backup
   ```

   Confirm `Backup written: registration-...` appears and note that incident stamp.
   Then [save the activity log](logging.md#keeping-the-activity-log-through-a-restore).
   The law asks to keep it for 12 months, and the next step removes its newest rows.
4. Pin `PREV_IMAGE` as `REGISTRATION_IMAGE` in `.env`. Validate `$STAMP.dump` and
   `$STAMP.media.tar` (`Backup OK`), recreate the `registration` database, `pg_restore`
   `$STAMP.dump`, and restore `$STAMP.media.tar` per
   [`production.md#restore`](production.md#restore) — **stopping before
   `docker compose up -d`**.
5. **Extend restored unpaid holds before starting `api`** using
   [Post-outage unpaid hold extension](#post-outage-unpaid-hold-extension), passing
   total elapsed minutes since `$STAMP` as `OUTAGE_MINUTES`. This prevents restored
   `payment_due_at` timestamps in the past from expiring immediately when `api` boots.
6. Start the stack:

   ```sh
   docker compose up -d
   ```

7. Wait for `/api/health/` to return `200`, then re-sync organizer permissions:

   ```sh
   docker compose exec api registration-hub manage bootstrap_organizers
   ```

   Open a tournament cover image and an admin payment proof, then resume Uptime Kuma
   monitors.
8. **Reconcile post-`$STAMP` writes:** Inspect
   `/srv/incident/registration-<incident>.dump` (via a separate
   [`registration-hub-drill`](production.md#restore-drill) stack or `pg_restore`) and
   `/srv/incident/registration-<incident>.media.tar` for any registrations, payment
   attempts, or competition changes submitted after `$STAMP`. Contact affected
   submitters and re-apply verified organizer actions. Put the activity log rows back, or
   keep the saved file if this release has no activity log. **Delete the incident files from
   `/srv/incident` once reconciliation is done** — `BACKUP_DIR`'s 14-day cleanup does
   not run there, and those files contain personal data and payment proofs.

## Playbook 2: App outage, 500 spike, or database unreachable

1. Pause Uptime Kuma monitors.
2. Read the recent `web`, `api`, `db` and `backup` logs in the journal.
3. Check `/api/health/` (`200` vs `503`) and the Discord alert channel.
4. Restart in order (SWAG briefly serves `502` while containers are stopped or cycling):
   1. Stop `web` and `api` first so `api`'s 60-second loop cannot expire overdue holds
      as soon as `db` returns and a hung `api` container actually restarts:

      ```sh
      docker compose stop web api
      ```

   2. Restart the database and wait until healthy (`up -d --wait db` alone leaves a
      running-but-unhealthy container untouched):

      ```sh
      docker compose restart db
      docker compose up -d --wait db
      ```

      If `db` stays down or unhealthy, check `docker compose logs db` and `df -h`:

      - **Full disk:** free disk space first, then re-run `docker compose restart db`
        and `docker compose up -d --wait db`. Do **not** replace the database volume.
      - **Damaged database files (`db` cannot start):**
        1. Stop `backup` (`docker compose stop backup`), choose the latest good backup
           `$STAMP`, and run the first validation block in
           [`production.md#restore`](production.md#restore). **Continue only after it
           prints `Backup OK`.**
        2. Archive the uploads volume to `/srv/incident/media.tar` and the damaged
           database volume to `/srv/incident/db`, then recreate a clean database
           volume (the live volume is removed only if both copies succeed):

           ```sh
           sudo install -d -m 0700 /srv/incident /srv/incident/db
           docker compose rm -sf db
           docker run --rm -v registration-hub-production_registration-media:/from:ro \
             -v /srv/incident:/to postgres:19 tar -C /from -cf /to/media.tar . &&
             docker run --rm -v registration-hub-production_registration-db:/from:ro \
               -v /srv/incident/db:/to postgres:19 cp -a /from/. /to/ &&
             docker volume rm registration-hub-production_registration-db &&
             docker compose up -d --wait db
           ```

        3. Finish [`production.md#restore`](production.md#restore) from its restore
           block (which extends unpaid holds using minutes since `$STAMP` and runs
           `docker compose up -d`). **After a restore, skip to step 5** (do not run
           steps 4.3–4.4 again). Compare `/srv/incident/media.tar` with the restored
           uploads and contact players whose proofs are newer than `$STAMP`. Save the
           newest activity records
           [from Loki](logging.md#keeping-the-activity-log-through-a-restore). Delete
           both `/srv/incident/db` and `/srv/incident/media.tar` once post-incident
           inspection and reconciliation are done.
   3. If unpaid holds were affected, run
      [Post-outage unpaid hold extension](#post-outage-unpaid-hold-extension) while
      `web` and `api` are still stopped.
   4. Start `api`, then `web` (and `backup` if stopped):

      ```sh
      docker compose up -d api
      docker compose up -d web backup
      ```

5. Confirm `/api/health/` returns `200`, check recent `api` logs, and resume Uptime
   Kuma monitors.

### Post-outage unpaid hold extension

[`reservations.py`](../../server/registrations/reservations.py) enforces
`payment_due_at` lazily on division reads and writes even when
`ENABLE_SCHEDULER=false`, and `api` runs `expire_unpaid_registrations` when it starts.

Run this command while `web` and `api` are **stopped** and `db` is healthy. It shifts
each eligible active unpaid hold by `F("payment_due_at") + timedelta(minutes=OUTAGE_MINUTES)`
inside `transaction.atomic()` to preserve each player's remaining hold window:

```sh
OUTAGE_MINUTES=45
docker compose run --rm --no-deps -e OUTAGE_MINUTES="$OUTAGE_MINUTES" api \
  manage shell -c '
import os
from datetime import timedelta
from django.db import transaction
from django.db.models import Exists, F, OuterRef
from registrations.models import PaymentAttempt, Registration

delta = timedelta(minutes=int(os.environ["OUTAGE_MINUTES"]))
protected = PaymentAttempt.objects.filter(
    registration_id=OuterRef("pk"),
    status__in=(PaymentAttempt.Status.PENDING, PaymentAttempt.Status.VERIFIED),
)
with transaction.atomic():
    updated = (
        Registration.objects.annotate(has_protected=Exists(protected))
        .filter(
            status__in=Registration.active_statuses(),
            fee_amount_snapshot__gt=0,
            payment_due_at__isnull=False,
            has_protected=False,
        )
        .update(payment_due_at=F("payment_due_at") + delta)
    )
print(f"Extended {updated} active unpaid hold(s) by {delta}.")
'
```

**Policy on `registration_closes_at`:** The extended `payment_due_at` **may pass
`tournament_game.registration_closes_at`**. Initial submission caps `payment_due_at`
at `registration_closes_at`
([`services.py`](../../server/registrations/services.py#L341-L345)), whereas
post-submission recovery for entries already submitted before close is uncapped
(matching rejected-proof hold renewal in
[`services.py`](../../server/registrations/services.py#L833-L836)).

> [!IMPORTANT]
> Never flip `EXPIRED` rows back to `SUBMITTED` in the shell: division capacity or
> gamer-tag slots may already have been claimed while expired. Players with `EXPIRED`
> entries use the website's expired-entry retry flow; players who already transferred
> money during the outage contact USEC for manual organizer handling.

## Playbook 3: Authentik SSO outage

- **Impact:** Existing Django sessions remain valid until expiry (12 hours for staff).
  New OIDC sign-ins fail. Website and admin sign-out degrade cleanly to local session
  logout ([`views.py`](../../server/accounts/views.py#L52-L77)). Guest tournament
  registration and guest saved-access payment proof upload remain operational.
- **Emergency admin access:** Sign in at `/admin/login/` using the `createsuperuser`
  local password ([`RateLimitedModelBackend`](../../server/accounts/backends.py); see
  [security rate limits](security-rate-limits.md)).

## Playbook 4: Data or bracket mistake, or scheduler misfire

1. **Quiet monitors first:** Pause Uptime Kuma push monitors
   (`expire_unpaid_registrations` alerts after 5 minutes without pings). The `api` log
   stays in the journal when the container is replaced.
2. **Choose the right freeze level:**
   - To stop only the background 60-second `expire_unpaid_registrations` and 24-hour
     `sync_banks` loop (see
     [`registration-hub.sh`](../../docker-scripts/registration-hub.sh)): set
     `ENABLE_SCHEDULER=false` in `.env` and run `docker compose up -d api`. Note that
     submissions, proof uploads, and organizer reviews still call
     `expire_due_registrations` lazily.
   - **If expiry itself is misfiring:** `ENABLE_SCHEDULER=false` is not enough —
     **stop `web` and `api`** (`docker compose stop web api`) while investigating.
3. Back up before applying any fix:

   ```sh
   docker compose exec backup registration-hub backup
   ```

   Confirm `Backup written: registration-...` appears.
4. Prefer built-in Django Admin Competition result, TFT, and lifecycle corrections
   (which preserve `ChangeSet` audit history) over database restore. Reserve full
   database and media restore ([`production.md#restore`](production.md#restore)) for
   systemic corruption.
5. **Exit steps:**
   1. If `api` was stopped (for an expiry fault or offline investigation), fix the
      fault first and **run
      [Post-outage unpaid hold extension](#post-outage-unpaid-hold-extension) while
      `web` and `api` are still stopped**, passing the minutes `api` was stopped as
      `OUTAGE_MINUTES`, so unpaid holds that crossed `payment_due_at` while `api` was
      down do not expire immediately on restart.
   2. Set `ENABLE_SCHEDULER=true` in `.env`, run `docker compose up -d`, verify
      `/api/health/` returns `200` and inspect `docker compose logs --tail=50 api`.
   3. Resume Uptime Kuma monitors.
