# Production deployment

Production runs [`compose.production.yaml`](../../compose.production.yaml) behind
the SWAG reverse proxy. It matches staging, minus the weekly demo reset.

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
3. Start the stack and load the base data:

   ```sh
   docker compose up -d
   docker compose exec api registration-hub manage import_institutions
   docker compose exec api registration-hub manage bootstrap_organizers
   docker compose exec api registration-hub manage createsuperuser
   ```

4. Create the proxy config from the staging one, using your own hostname, then
   reload SWAG:

   ```sh
   sed -e 's/staging\.giaidau\.hcmusec\.com/YOUR.HOSTNAME/' \
       -e 's/registration-hub-staging/registration-hub-production/' \
       swag.subdomain.conf > /path/to/swag/nginx/proxy-confs/YOUR-NAME.subdomain.conf
   ```

5. In Django Admin, fill in **Payment settings** and check the receiving account.

Staging and production can share one server and one SWAG network. Each stack has its
own proxy names (`registration-hub-staging-*`, `registration-hub-production-*`).
Before starting production next to an existing staging stack, update staging's
Compose file and proxy config together, because the old `api` and `web` names would
match both stacks.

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

A failed job is logged as `Scheduler: ... failed` and runs again at its next turn.
Set `ENABLE_SCHEDULER=false` to turn both off. If Uvicorn dies, the container exits
and Docker restarts it.

## Upgrade

```sh
# set the new REGISTRATION_IMAGE in .env
docker compose pull
docker compose up -d
```

Migrations run when `api` starts.
