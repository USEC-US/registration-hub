# Logging Design

Date: 2026-12-30
Status: Approved

Items marked **(my call)** were filled in by the writer, not decided in conversation.

## Intent

Keep the records that Vietnam's cybersecurity rules ask for, and make the site's traffic
and errors visible. The same work gives organizers dashboards.

## What the rules ask for

Read from the official gazette copy of Decree 333/2026/NĐ-CP (in force since 2026-08-19)
and the consolidated Cybersecurity Law 116/2025/QH15 (in force since 2026-07-01). This is
not legal advice.

| Rule | Text in short | Covered by |
| --- | --- | --- |
| Decree 16.6.b | Log the account, login and logout times, IP and source port at both | Activity log |
| Decree 16.6.b | Log how posted information was processed | Activity log, plus the existing registration status history and admin history |
| Decree 16.6.c, 20.3 | Logs can be retrieved for at least 12 months | 13-month retention |
| Decree 16.3.c | Answer a valid request within 24 hours, or 3 hours in an emergency | Admin search and a written procedure |

## Goals

- Every login, logout, registration submission and payment proof upload is recorded with
  its time, IP and, for visitor requests through Cloudflare, source port.
- An authorized person can find all activity of one account, IP or registration in minutes.
- Logs survive an upgrade, and a copy survives losing the VPS.
- Dashboards show traffic, errors, `429` responses and response times.
- A broken logging server never slows down or breaks the site.

## Non-goals

- Verifying accounts by phone number. Accounts are a convenience here, and
  this would collect more personal data. Decided 2026-12-30.
- Requiring an account to register a team.
- Metrics, traces and browser error reporting. They can be added later.
- Cloudflare Observability as a log store. It keeps logs for 7 to 30 days.
- Shipping staging logs.

## Approaches

1. **Activity log only.** Least upkeep, but no dashboards, and recent logs are lost with
   the VPS.
2. **Activity log in Postgres, everything also in Loki on a second machine (chosen).** The
   legal record does not depend on Loki, and Loki holds a second copy. Costs one more
   machine to look after.
3. **Everything only in Loki.** No new table, but a long outage or full disk leaves gaps
   in the legal record, and finding one person's history is slower.

A plain log file was also considered. The source port arrives after the event, a file
cannot share a transaction with the submission, and it needs its own rotation and backup.

## Design

```text
Visitor -> Cloudflare -> SWAG (NGINX) -> api -> Postgres: activity log (13 months)
               |              |           |
               |              |           +-> stdout, with a JSON copy of each event
               |              +-> access log          |
               |                      +---------------+
               |                      v
               |                    Alloy -- Tailscale --> Loki -> Grafana
               |                                           (Vietnam, HDD, 13 months)
               +-- Logpush: source ports --> api -> fills in the activity log
```

### Step 0: Check Logpush first

Before building on it, create a Logpush job for the zone's `http_requests` dataset and
confirm that:

- the account can create the job at no cost for the expected volume (25 GB a month is free);
- its `RayID` equals the `Cf-Ray` request header without the `-XXX` data center suffix;
- `ClientSrcPort` is filled in;
- Cloudflare's own security rules do not block the push to our hostname.

If this fails, source ports stay empty and the rest of the design is unchanged.

### Step 1: Activity log

**Table.** One row per event:

| Field | Notes |
| --- | --- |
| time | When it happened |
| event | Login, logout, session ended by Authentik, registration submitted, payment proof uploaded |
| user id, email | Plain copies, not a foreign key, so the row survives account deletion. Empty for guests |
| IP | `REMOTE_ADDR`, which already holds the visitor's address. Can be empty |
| source port | Empty until Logpush delivers it |
| ray id | `Cf-Ray` without the suffix. Links the row to Cloudflare's log |
| registration id | Plain number, for submissions and proof uploads |

Names, phone numbers, Facebook, Discord, student IDs and access credentials are never
written to it.

**When rows are written**

- Login and logout cover both the website and Django Admin, including password sign-in.
- Submissions and proof uploads write their row in the same transaction as the data. A
  replayed submission that creates nothing writes no row.
- When Authentik ends a session, the request comes from Authentik, so the row has no IP or
  port. A session that simply expires has no event.

**Copy for Loki.** After the transaction commits, the same event is printed as one JSON
line. This logger must stay on even when `LOG_LEVEL` is `ERROR`. When a port arrives, a
second line repeats the ray id with the port. If the copies differ, Postgres is the main
record.

**Source ports.** A new endpoint receives the Logpush batches. It:

- accepts only `POST` with a secret token in a header, compared in constant time, and
  refuses everything when no token is configured;
- limits both the compressed and the unpacked size, because the body is gzip;
- accepts Cloudflare's test upload, `{"content":"test"}`;
- fills in the port only where the ray id matches and the port is empty, so repeated
  batches are harmless, and ignores unknown ray ids.

The Logpush job sends only `RayID`, `ClientSrcPort` and `EdgeStartTimestamp`, filtered to
this hostname and the login, logout, submission and proof paths. Those paths include the
Authentik logout route, the login callback and the admin sign-in.

**Looking things up.** Django Admin gets a read-only list, searchable by email, IP and
registration id and filtered by date. Only superusers can see it. Nobody can add, change or
delete rows there. **(my call)**

**Deleting old rows.** The existing scheduler deletes rows older than 400 days once a day.
400 days leaves a margin over the 12-month minimum. **(my call)**

**Size.** Measured on Postgres 19 with made-up rows: 100,000 events take 23 MB with
indexes, and 14 daily backups of them about 63 MB.

### Step 2: Loki and Grafana

**On the VPS**

- The production containers log to the system journal instead of Docker's default files.
  Logs then survive an upgrade, and the journal's size limit caps the disk use. This also
  avoids giving Alloy the Docker socket or Docker's container directory, which contains
  secrets. The VPS runs systemd. **(my call)**
- The site's SWAG config writes its own access log in JSON: time, IP, method, path without
  the query string, status, size, response time and ray id. Other sites on the same SWAG
  are not included.
- Alloy reads this project's journal entries and that access log, and sends them to Loki
  over Tailscale. It keeps its position on disk and must wait and retry when Loki is
  unreachable, never give up on a batch. After an outage it continues where it stopped, as
  long as the lines are still in the journal.
- Alloy removes query strings from the API's request lines, because the login callback
  carries a sign-in code.

**On the logging server**

- One Loki process with file storage on the HDD, and Grafana. A Compose file and the
  configuration live in this repository, with fixed image versions.
- Loki has no sign-in of its own. It listens only on the Tailscale address, and the
  Tailscale rules let only the VPS reach it. Grafana is also Tailscale-only, for admins.
- Retention is 400 days. Loki rejects lines older than 7 days by default; raise this to
  30 days so a long outage can be caught up. **(my call)**
- One dashboard: requests, response times, `4xx`/`5xx`/`429` counts, slowest paths and
  recent errors.

**Watching it.** Loki does not free space when the disk fills up. A small scheduled check
on the logging server calls a push URL in the existing Uptime Kuma only while the disk is
under 80% full, Loki answers, and logs arrived in the last 15 minutes. One monitor then
covers a full disk, a stopped Loki, a stopped Alloy and a dead server. **(my call)**

## When something fails

| Failure | Result |
| --- | --- |
| Logging server or Tailscale is down | The site and the activity log are unaffected. Alloy catches up later |
| Logpush stops | New rows have no port. Cloudflare does not send missed logs again |
| The activity row cannot be written for a submission | The submission fails too, and the visitor can retry |
| The activity row cannot be written for a login or logout | The person can still sign in or out, and the error is logged and sent to Discord |
| VPS is lost | Restore the last backup. Loki has the events since then |

## Documentation

A new `docs/deployment/logging.md` covers setup, the Logpush job, Tailscale rules, and how
to answer an official request: check that it is genuine, search, export, and record what
was handed over. `production.md`, `security-rate-limits.md`, `RELEASE-TODO.md` and
`.docker.env.example` are updated to match.

## Done when

- Tests cover every event type, including guest, admin password and Authentik-ended
  sessions; rollback leaving neither a row nor a JSON line; and rows surviving account
  deletion.
- Tests cover the Logpush endpoint: wrong or missing token, oversized body, test upload,
  repeated batch and unknown ray id.
- Tests cover deletion at the 400-day boundary.
- On production, a real login shows the right IP and port in Django Admin and in Grafana.
- With Loki stopped for an hour, the site works normally and the missing hour appears in
  Grafana after Loki returns.
- Logs from before an upgrade are still readable after it.

## Left to the builder

Names, module layout, admin layout, dashboard layout, exact image versions, and how the
Alloy container reaches the Tailscale address.
