## Local development

Copy `.env.example` to `.env`, then adjust database settings for your local environment.

Useful commands:

```powershell
uv run python manage.py migrate
uv run python manage.py bootstrap_organizers
uv run python manage.py sync_banks
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py import_institutions
uv run python manage.py check
uv run pytest
uv run ruff check .
```

API documentation is mounted at `/api/docs/`. It is public while `DEBUG=True` and staff-only while `DEBUG=False`.

The bank catalogue and receiving-bank selector are available in Django Admin.
See [bank catalogue operations](../docs/payments/bank-catalogue.md) for initial
setup, manual refresh, and daily scheduling.

## Development seed data

After applying migrations, create or restore the local testing scenarios with:

```powershell
uv run python manage.py seed_dev_data
```

The command creates predictable credentials and normally requires `DEBUG=True`. For an intentional non-production test database configured with `DEBUG=False`, the explicit override is:

```powershell
uv run python manage.py seed_dev_data --allow-non-debug
```

Never use the override against a production database.

Test accounts:

| Role | Email | Password |
| --- | --- | --- |
| Player | `player@email.com` | `player@123` |
| Organizer | `organizer@email.com` | `organizer@123` |
| Admin | `admin@email.com` | `admin@123` |

The website has no password sign-in. Sign in to `/admin/` as the organizer or admin and the
website uses the same session; use an Authentik account to test as a player.

The organizer is a least-privilege staff member in the `Organizers` group. The admin is a separate superuser so organizer permission boundaries remain testable.

## Organizer review and history

Run `uv run python manage.py bootstrap_organizers` after migrations, then add active
staff accounts to the **Organizers** group. The command grants registration view
and change, payment-attempt view and change, bank view and refresh, payment-setting
view, and the relevant tournament permissions. Only superusers can change the
receiving bank account. The command does not grant deletion or account management. For narrower access, adjust the Organizers group's
permissions after bootstrapping; rerunning the command restores its default grants.

In **Registrations**, start review, then approve or reject with a reason. To undo
an approval or remove a team that drops out, open the entry and use **Withdraw**,
which also needs a reason and frees the slot. If someone registered another
player's gamer tag, **Release a gamer tag** lets the real owner register; the review
panel then warns when two active entries share a tag. A team in a published bracket must be
withdrawn in the competition first. Paid
approval verifies a submitted image proof and requires both registration-change
and payment-attempt-change permissions. Bulk approval shows the effect on each
selected registration before confirmation; bulk rejection requires a reason.
Payment attempts remain read-only in admin. Check a registration's **History**
for actor and state changes, its status-event inline for reasons, and the
payment-attempt detail for reviewer, time, and note. Bank refresh entries appear
in each affected bank's **History**. Tournament, division, and payment-setting
edits use Django's built-in admin history. Players see the reason when their
registration is rejected or withdrawn, so never put credentials, private contact details or
internal remarks in it.

Seeded tournament slugs:

- `dev-usec-current`: open, full, and upcoming registration scenarios;
- `dev-usec-archive`: closed and rejected historical scenarios;
- `dev-usec-draft`: unpublished admin-only scenario.
- `dev-sponsor-open`: paid eight-team Valorant and League of Legends divisions;
  Valorant is expired and League of Legends is open with a published bracket;
- `dev-sponsor-arena`: free eight-team Arena of Valor division;
- `dev-sponsor-expired`: paid eight-team Counter-Strike 2 and Rocket League
  divisions with expired registration windows.
- `dev-fpt-shop-uni-tour-2026`: synthetic 16-team Arena of Valor bracket modeled
  on the workbook's LQM South single-elimination structure; no workbook identities
  or results are imported.
- `dev-usec-double-elimination`: free synthetic Valorant (16 teams, ready reset
  bracket) and League of Legends (five teams, completed no-reset bracket).
  See the [double-elimination guide](../docs/testing/competition-double-elimination.md)
  for series allocation, organizer operation, and migration safety.

Rerunning the command resets the three documented accounts, the `dev-usec-*`,
`dev-sponsor-*`, and `dev-fpt-*` tournament configuration, and command-owned
registrations within those tournaments. It does not flush the database, remove
registrations submitted by other accounts, or modify unrelated tournaments.
