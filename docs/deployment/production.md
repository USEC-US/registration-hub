# Production deployment

Production runs [`compose.production.yaml`](../../compose.production.yaml) behind
the SWAG reverse proxy. It matches staging, minus the weekly demo reset, plus a
`backup` service.

## First deployment

1. On the server, create a directory for the stack. Copy `compose.production.yaml`
   into it as `compose.yaml`.
2. Copy [`.docker.env.example`](../../.docker.env.example) next to it as `.env` and
   fill in the shared and production sections. Compose refuses to start while a
   required value is missing.
   - Use a new `SECRET_KEY` and `DB_PASSWORD`, never the staging ones.
   - `REGISTRATION_IMAGE` must be a fixed tag: a release (`:1.2.3`) or a commit
     (`:sha-abc1234`). There is no default, so an upgrade is always deliberate.
   - `PUBLIC_HOST` must not contain `staging`. The site shows the demo banner on
     any hostname that does.
3. Start the stack and follow the `api` log until it shows `Uvicorn running on`, which
   means migrations are done. Then press Ctrl+C:

   ```sh
   docker compose up -d
   docker compose logs -f api
   ```

   Load the base data:

   ```sh
   docker compose exec api registration-hub manage import_institutions
   docker compose exec api registration-hub manage bootstrap_organizers
   docker compose exec api registration-hub manage createsuperuser
   ```

4. Create the proxy config from the staging one, using your own hostname, then
   reload SWAG:

   ```sh
   sed -e 's/staging\.giaidau\.hcmusec\.com/YOUR.HOSTNAME/' \
       -e 's/registration-hub-staging/registration-hub-production/' \
       -e 's/registration_hub_staging/registration_hub_production/' \
       swag.subdomain.conf > /path/to/swag/nginx/proxy-confs/YOUR-NAME.subdomain.conf
   ```

5. In Django Admin, sign in as the superuser, fill in **Payment settings** and check
   the receiving account. Organizers can view these settings but not change them.
6. Back up the finished setup. The automatic backup at first start ran before any of
   it existed, and the next one is 24 hours away:

   ```sh
   docker compose exec backup registration-hub backup
   ```

Staging and production can share one server and one SWAG network. Each stack has its
own proxy names (`registration-hub-staging-*`, `registration-hub-production-*`).
Before starting production next to an existing staging stack, update staging's
Compose file and proxy config together, because the old `api` and `web` names would
match both stacks.

## Sign-in with Authentik

Players and organizers sign in with their USEC account. The website and Django Admin share
one session, so signing in or out of one does the same for the other. In Authentik, create
one OAuth2/OpenID provider for each environment:

- **Client type:** confidential.
- **Redirect URI (strict):** `https://YOUR.HOSTNAME/api/auth/oidc/authentik/login/callback/`,
  or `http://localhost:8000/api/auth/oidc/authentik/login/callback/` for development.
- **Post-logout redirect URI (strict):**
  `https://YOUR.HOSTNAME/api/auth/oidc/authentik/logout/callback/`. Signing out
  continues to Authentik.
- **Logout URI:** `https://YOUR.HOSTNAME/api/auth/oidc/authentik/logout/backchannel/`, with
  the logout method **Back-channel**. Ending a session in Authentik then ends it here too.
  Authentik's server must be able to reach this address, so it does not work with
  `localhost`.
- **Invalidation flow:** `default-provider-invalidation-flow`. After signing out here, people
  see a page where they can also sign out of Authentik. On a shared computer they must do
  that, or the next person can sign straight back in. `default-invalidation-flow` always
  signs out of Authentik and its other apps instead.
- **Signing key:** an RSA key. Without one, back-channel logout is refused.
- **Scopes:** `openid`, `profile` and `email`. The default `profile` scope sends the
  groups.
- **Subject mode:** never change it after the first sign-in. Accounts are matched only by
  subject, so a new mode locks everyone out of their existing account.

Set `OIDC_SERVER_URL` (the provider's issuer), `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET`
in `.env`.

Members of the Authentik group `USEC Organizers` become organizers when they sign in, and
lose that access at the next sign-in after leaving the group. Staff sessions last 12
hours. To remove access at once, remove the group and also end the person's sessions in
Authentik. This does not end sessions started with a password; for those, clear
**Active** on the user in Django Admin.

Names come from Authentik and are updated at each sign-in, so they cannot be edited on the
website. Changes made in Django Admin are replaced at the next sign-in with Authentik.

The superuser from `createsuperuser` can use both sign-ins. Sign in with its password and
choose **Connect USEC account** on the admin home page. The password keeps working for
when Authentik is down. That USEC account then has superuser access, so it must use MFA.
Password sign-in has no second factor, so choose a long, unique password.

Accounts are never connected by email alone. Until a local account is connected, a USEC
account with the same email cannot sign in.

## Uploaded files

Django serves both kinds of upload, and the proxy forwards only these two paths:

- `/media/tournaments/` is public (cover images).
- `/media/payment-proofs/` requires the submitter or an organizer. See
  [payment images](payment-images.md).

Never point the proxy at the media volume directly.

## Scheduled jobs

The `api` container runs these itself:

| Job | When |
| --- | --- |
| `expire_unpaid_registrations` | every 60 seconds |
| `sync_banks` | at start, then every 24 hours |
| `purge_activity` | at start, then every 24 hours |

A failed job is logged as `Scheduler: ... failed`. Expiry runs again a minute later,
the others an hour later. Expiry logs nothing when no registration was due.
Set `ENABLE_SCHEDULER=false` to turn all of them off. If Uvicorn dies, the container exits
and Docker restarts it.

## Logs

`docker compose logs api` shows requests and the full traceback of any server error.
Set `LOG_LEVEL` in `.env` to change how much is logged (default `INFO`), then run
`docker compose up -d`. Keep it at `ERROR` or lower, because `CRITICAL` hides
tracebacks.

All containers log to the systemd journal, so their logs survive an upgrade.
`docker compose logs` shows only the current container. For earlier ones too:

```sh
sudo journalctl COM_DOCKER_COMPOSE_PROJECT=registration-hub-production \
    COM_DOCKER_COMPOSE_SERVICE=api --since "2 days ago"
```

Some systems keep the journal only in memory and lose it at a restart. **Before the first
start**, put this in `/etc/systemd/journald.conf.d/registration-hub.conf`, then run
`sudo systemctl restart systemd-journald`:

```ini
[Journal]
Storage=persistent
SystemMaxUse=2G
```

The limit covers the whole server's journal. The oldest lines go first. Sign-ins and
submissions are also recorded for 400 days, and all logs can be sent to Grafana. See
[logging](logging.md).

## Monitoring

Run the uptime monitor on a machine that shares nothing with this server, or it goes
down together with the site. These steps use [Uptime Kuma](https://github.com/louislam/uptime-kuma).

| Monitor | Type | Heartbeat interval |
| --- | --- | --- |
| `https://YOUR.HOSTNAME/` | HTTP(s), certificate expiry notification on | 60 seconds, 2 retries |
| `https://YOUR.HOSTNAME/api/health/` | HTTP(s) | 60 seconds, 2 retries |
| `expire_unpaid_registrations` | Push | 5 minutes |
| `sync_banks` | Push | 26 hours |
| Backup | Push | 26 hours |
| [Offsite backup](offsite-backup.md) | Push | 26 hours |
| [Log collection](logging.md) | Push | 15 minutes |

`/api/health/` answers `200` when Django can reach the database, and `503` when it
cannot.

Each push monitor has its own URL. Put them in `.env` as
`PING_URL_EXPIRE_REGISTRATIONS`, `PING_URL_SYNC_BANKS` and `PING_URL_BACKUP`, then run
`docker compose up -d`. A job calls its URL only after it succeeds, so the monitor
alerts when the job fails or stops running. Backups made by hand do not call it. A call
that does not get through is logged as `Monitor ping failed.`

Set `DISCORD_ALERT_WEBHOOK` to a Discord webhook URL to hear about unhandled server
errors. The message has only the site, URL pattern and error type, because the rest can
contain player data; find the traceback in the `api` log. The same error is sent at most
once every 10 minutes. Errors in scheduled jobs and live-update connections are not sent.

Anyone with these URLs can fake a successful job or post in the channel, so keep them
secret. See the [incident and rollback runbook](incident-rollback.md) for pausing
monitors during planned stops or rollbacks and responding to `/api/health/` `503` or
Discord alerts.

## Backups

The `backup` service writes two files to `BACKUP_DIR` when it starts and every 24
hours after that:

- `registration-<time>.dump`: the database
- `registration-<time>.media.tar`: uploaded files

It retries a failed backup after one hour. After each successful backup it deletes
files older than 14 days. Each media file is a full copy, so allow about 14 times the
size of the uploads.

The files contain personal data and payment proofs, and are readable by root only.
`BACKUP_DIR` is on the same server, so **copy it to another machine regularly**;
otherwise losing the server loses the backups too. [Offsite backups](offsite-backup.md)
sets up a daily encrypted copy.

Back up on demand, for example before an upgrade, and check recent runs:

```sh
docker compose exec backup registration-hub backup
docker compose logs --since 48h backup
```

## Restore

This replaces the current database and all uploaded files. Back up first if anything
in them matters. From the stack directory, choose the backup and check that both of
its files are readable:

```sh
STAMP=registration-20261222-030000   # the backup to restore
BACKUP_DIR=/srv/registration-backups # same value as in .env

docker compose run --rm --no-deps backup pg_restore --list "/backups/$STAMP.dump" >/dev/null &&
    sudo tar -tf "$BACKUP_DIR/$STAMP.media.tar" >/dev/null &&
    echo "Backup OK"
```

If the current database still works,
[save the activity log](logging.md#keeping-the-activity-log-through-a-restore) now. The law
asks to keep it for 12 months, and a restore removes its newest rows. Put them back at the
end.

**Continue only if it printed `Backup OK`.** The next steps delete the current data. Run
them in order. `backup` is stopped too, so it cannot save a half-restored database:

```sh
docker compose stop web api backup
docker compose up -d --wait db
docker compose exec db dropdb -U registration --force registration
docker compose exec db createdb -U registration registration
docker compose run --rm backup \
    pg_restore --exit-on-error --single-transaction -d registration "/backups/$STAMP.dump"
sudo cat "$BACKUP_DIR/$STAMP.media.tar" |
    docker compose run --rm -T --no-deps --entrypoint sh api -c \
    'find /app/server/media -mindepth 1 -delete && tar -C /app/server/media -xf -'
```

Before running `docker compose up -d` after an outage or Tier 2 rollback, run
[post-outage unpaid hold extension](incident-rollback.md#post-outage-unpaid-hold-extension)
with `OUTAGE_MINUTES` set to the minutes since the backup in `$STAMP` was taken, so
restored deadlines in the past do not expire on boot. Then start the stack:

```sh
docker compose up -d
```

Then sign in to the admin, open a registration with a payment proof, and open a
tournament page with a cover image.

### Restore drill

Do this on the server once before accepting real registrations, and again after
changing the backup setup. Restore into a separate project so production is not
touched: put a copy of `compose.yaml` and `.env` in another directory, change its
`name:` to `registration-hub-drill`, point `BACKUP_DIR` at a copy of the backups, and
change `registration-hub-production-` in its network aliases to
`registration-hub-drill-`. Set `ENABLE_SCHEDULER=false`, so the drill does not expire
registrations. Empty every `PING_URL_*` and `DISCORD_ALERT_WEBHOOK`, or the drill's
backups would hide a failure of the real ones. Run the restore steps there, compare the
number of registrations with production, then remove the drill with
`docker compose down -v` **from the drill directory**.

## Upgrade

Record the current `REGISTRATION_IMAGE` from `.env` as `PREV_IMAGE`, set the new
`REGISTRATION_IMAGE` in `.env`, and pull while live containers keep running:

```sh
docker compose pull
```

Check for unapplied migrations **with `--plan`** before touching running containers
(`manage` runs `manage.py` directly without applying migrations or starting the
scheduler):

```sh
docker compose run --rm --no-deps api manage migrate --check --plan
```

Follow the branch matching its exact exit status and output:

- **Exit `0` printing `Planned operations:` followed by `No planned migration operations.` → `TIER=1` deploy (no new migrations):**
  1. Run `docker compose exec backup registration-hub backup`. Continue only after
     `Backup written: registration-...` appears, and record `(PREV_IMAGE, STAMP, TIER=1)`.
  2. Start the new release, wait for `/api/health/` to return `200`, and update
     organizer permissions:

     ```sh
     docker compose up -d
     ```

     Once `/api/health/` returns `200`:

     ```sh
     docker compose exec api registration-hub manage bootstrap_organizers
     ```

- **Exit `1` printing `Planned operations:` followed by the migrations → `TIER=2`
  deploy (migrations will run when `api` starts):**
  1. Pause Uptime Kuma monitors.
  2. **Stop `web` and `api` first** so zero player or organizer writes occur between
     the backup and the migration:

     ```sh
     docker compose stop web api
     ```

  3. Run `docker compose exec backup registration-hub backup`.
     - **Continue only if it prints `Backup written: registration-...`**, recording
       `(PREV_IMAGE, STAMP, TIER=2)`.
     - **If the backup fails:** do **not** run `docker compose up -d` with the new
       image (that would apply migrations without a restore point). Restore
       `PREV_IMAGE` in `.env` first, run
       [post-outage unpaid hold extension](incident-rollback.md#post-outage-unpaid-hold-extension)
       for the minutes `api` was stopped, bring the previous release back up with
       `docker compose up -d`, verify `/api/health/` returns `200`, resume Uptime Kuma
       monitors, and fix the backup failure before retrying.
  4. While `web` and `api` are still stopped, run
     [post-outage unpaid hold extension](incident-rollback.md#post-outage-unpaid-hold-extension),
     counting the minutes since `docker compose stop web api` plus a few minutes for
     the migration.
  5. Start the new release:

     ```sh
     docker compose up -d
     ```

  6. Wait for `/api/health/` to return `200` (so migrations have finished and any newly
     added permissions exist), then update organizer permissions and resume Uptime Kuma
     monitors:

     ```sh
     docker compose exec api registration-hub manage bootstrap_organizers
     ```

- **Any other output (traceback, database error, or configuration error without
  `Planned operations:`):** Restore `PREV_IMAGE` in `.env` and stop. Live containers
  were never replaced.

Migrations run when `api` starts. `bootstrap_organizers` brings organizer permissions
up to date, including removing ones they should no longer have. For rollbacks, see
the [incident and rollback runbook](incident-rollback.md).
