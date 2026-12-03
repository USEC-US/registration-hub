# Staging reset design

## Intent

Staging (`staging.giaidau.hcmusec.com`, run on a VPS with `docker compose pull && up`) accumulates
tester data forever and has no demo data. Make it a proper demo: disposable data, reset weekly or
on demand to the same seeded scenarios, with a public player login. Past experience: the seed DB
and the commands were lost because nothing was written down or in the repo.

## Goals

- Weekly automatic reset plus a manual command, both in the repo and documented.
- A reset wipes the database and uploaded media, then reseeds the existing development scenarios.
- Visitors see a player login and a note that data resets weekly.

## Non-goals

- Email or payment sandboxing, Turnstile changes, CI/CD changes, public-page or admin UI work.
- Preserving tester data across resets (they are told it is wiped).

## Anti-goals

- Predictable organizer/admin passwords on a public site (the seed hardcodes `organizer@123`,
  `admin@123`, which are public in the repo).
- Any way to wipe a real database by misconfiguration.

## Approaches

- **A. Sidecar service in `compose.staging.yaml` (chosen):** same image, shell loop sleeps to the
  next slot, runs the reset. Lives in the repo and starts with `up`; timer may drift after restarts.
- B. Host cron on the VPS: one line, but invisible in the repo and easily lost.
- C. Scheduled GitHub Actions over SSH: needs an SSH secret and a reachable VPS.

## Design

1. **`reset_staging` management command** (`server/registrations/management/commands/`):
   - Refuses unless `STAGING_RESET_ENABLED=true` and both `SEED_ORGANIZER_PASSWORD` and
     `SEED_ADMIN_PASSWORD` are set.
   - Runs `flush --noinput`, deletes everything under `MEDIA_ROOT`, then runs `seed_dev_data
     --allow-non-debug`.
   - Prints only the public player login.
2. **`dev_seed.py`**: organizer/admin passwords read from `SEED_ORGANIZER_PASSWORD` /
   `SEED_ADMIN_PASSWORD`, falling back to the current defaults. Local dev is unchanged.
   `ACCOUNT_CREDENTIALS` output in `seed_dev_data` must not print an overridden password.
3. **Entrypoint** (`docker-scripts/registration-hub.sh`): new `staging-reset` mode that loops,
   sleeping until Sunday 04:00 `Asia/Ho_Chi_Minh`, then runs the command. Must not fire twice for
   the same slot.
4. **`compose.staging.yaml`**: `STAGING_RESET_ENABLED` and the two `SEED_*` variables on the `api`
   service (the manual command runs through it); new `reset` service using the same image and
   `registration-media` volume, `TZ` set, joined to the `backend` network.
5. **Banner**: the staging dialog (`StagingBanner.svelte`, en + vi messages) shows the player
   login (`player@email.com` / `player@123`) and a weekly-reset note.
6. **Docs**: README and `.docker.env.example` get the new variables and the manual command
   `docker compose exec api registration-hub manage reset_staging`.
7. **Tests**: command refuses without the flag or passwords; with them it flushes, empties media,
   reseeds, and the organizer/admin passwords equal the env values; output omits them.

## Constraints

- The API keeps serving during a reset; a few seconds of errors are acceptable.
- Existing `seed_dev_data` tests keep passing.

## Left to the builder

Exact sleep/slot arithmetic in the shell loop (verify no double fire on Sunday), wording of the
banner text, and whether `flush` also needs the Organizers group rebuilt (`seed_dev_data` already
calls `bootstrap_organizers`).
