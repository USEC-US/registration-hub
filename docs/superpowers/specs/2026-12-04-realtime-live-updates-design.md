# Realtime Live Updates Design

Date: 2026-12-04
Status: Approved

## Intent

Nothing in the Registration Hub breaks without live updates, but two moments
feel dead without them:

- **Match day.** Many matches run at once, and one result can change others: a
  winner moves on, a group's standings change, a Swiss round fills. Teams
  watching the public bracket should see that without reloading.
- **Registration.** Teams and managers wait for organizers to approve them,
  especially for free tournaments that need a manual approval. Whoever has their
  registration open should see the status change when it happens.

This is project 1 of 2. Project 2 is **email notifications**: "you're approved"
and "your payment hold is about to expire". Those reach people who do *not* have
the page open, which a live connection cannot do. That project gets its own
design; this one only leaves it a clean place to hook in (see "Where changes are
announced").

This replaces the plan in `docs/TODO.md` Section 6, which called for Django
Channels with Redis.

## Goals

- The public bracket page updates by itself after any published change to its
  competition (results, corrections, advancement, new rounds, stage handoffs,
  endings). It shows the same data a manual reload would.
- A registration's status and payment state shown to its own submitter
  (signed-in account page, or a guest inside the registration flow) update by
  themselves when they change.
- Works with more than one API process or container. No process has to be the
  one that handled the save.
- If the live connection fails, every page still works exactly as it does
  today, and says it is not live.
- After a reconnect, or after missing messages, the page loads a fresh,
  complete copy of the data. It never trusts that it saw every message.

## Non-goals

- Email, browser push or any notification to someone who does not have the page
  open (project 2).
- Live updates inside the Django admin, including the organizer workspace and
  the match-day Results tab. Admin pages stay request/response.
- Live in-progress scores. Only saved results are announced.
- Sending data over the socket. Messages only say "this changed"; pages fetch
  the data through the existing HTTP API.
- Anything the browser sends besides subscribing. All changes keep going
  through the existing authenticated HTTP and admin paths.
- Pushing payment-hold countdowns. The page already counts down from
  `payment_due_at` on its own (`RegistrationPaymentPanel.svelte`).
- Redis, or any new running service.

## Anti-goals

It fails, even if it technically works, if any of these happen:

- A viewer sees a bracket that is half old and half new, or one that a reload
  would show differently and it never corrects itself.
- A save that was rolled back is announced, or a committed save is never
  announced to an open, connected page.
- Someone learns anything about a registration they could not read over HTTP,
  including that it exists or that its status changed.
- A failing or slow live connection makes the bracket page slower or broken.
- On match day, every result makes all viewers hit the API at the same instant
  hard enough to slow the organizer's own saves.

## Constraints and what exists today

- The API is one uvicorn process serving Django's async app (ASGI)
  (`docker-scripts/registration-hub.sh`). Locked versions: Django 6.0.7,
  uvicorn 0.53.0, psycopg 3.3.4, Python 3.15. Postgres 18 is the only shared
  service between containers.
- Production sits behind SWAG (nginx). `swag.subdomain.conf` sends only
  `/api/`, `/admin/`, `/static/` and payment-proof media to Django; everything
  else goes to SvelteKit. SWAG's default `proxy.conf` already forwards WebSocket
  upgrades and closes connections after 240 s without traffic.
- Every competition change goes through one function,
  `_record_change` (`server/competitions/command_support.py:42`). It runs inside
  the command's transaction, bumps `Competition.revision` and writes a
  `ChangeSet`. It has 33 call sites across the competition command modules.
- The public bracket page loads `getCompetitionSnapshot`, which already checks
  that the competition and its change list share one `competition_revision`
  (`web/src/lib/api/competitions.ts`).
- Every registration status change writes a `RegistrationStatusEvent`, in three
  places: `submit_registration` (`server/registrations/services.py` ~line 342),
  `_transition_registration` (same file, ~line 538) and
  `expire_due_registrations` (`server/registrations/reservations.py` ~line 90).
  Expiry is lazy: it is written when something next touches the division, not
  at the deadline.
- A private registration is read either by its signed-in submitter (JWT access
  token, kept in `localStorage`) or by a guest holding a saved credential sent
  as `X-Registration-Access`. The rule lives in `resolve_private_registration`
  (`server/registrations/permissions.py`).
- Browsers cannot attach headers to a WebSocket, so neither the JWT nor the
  guest credential can travel the way it does over HTTP.

## Spike evidence (2026-12-04)

A throwaway project (Django 6.0.7, Channels 4.3.2, Postgres 18, two separate
uvicorn processes) tested the options:

- **HTTP/1.1 connection limit, in a real browser.** With 10 SSE streams open on
  one host, a normal API call stalled for more than 5 s. With 10 WebSockets
  open, it returned in 3 ms. The dev servers only speak HTTP/1.1, so SSE would
  have made multi-tab development and testing unreliable.
- **`channels-postgres` 1.1.4** (PyPI): delivered across processes, but a race
  at startup started 3 listeners in one process and every message arrived 3
  times. It writes one database row per subscriber per broadcast; 1,228 expired
  rows were left behind. The listener does not reconnect if its connection
  drops.
- **Authentik's `django-channels-postgres`** (read, not run): fixes both
  problems with a lock-guarded listener and a reconnect loop, but still writes
  one row per subscriber, is marked alpha, is not on PyPI, and requires Django
  below 6.0.
- **The chosen approach** (Channels' in-process layer plus our own Postgres
  listener): one copy per socket; 500 sockets across both processes all got
  the message within 113 ms of the save request; a rolled-back save sent
  nothing; after both listener connections were killed from the database, both
  processes reconnected, told every socket to refetch, and the next save was
  delivered.

## Approaches

1. **Polling.** Pages refetch every 10 to 15 s. Nothing new to run, but updates
   lag and every open page keeps asking even when nothing changed. Rejected: it
   is the "static" feel this work is meant to remove.
2. **Server-Sent Events with a Postgres listener.** One-way fits the read-only
   design, but each stream holds one of the browser's 6 HTTP/1.1 connections per
   host. Rejected on the user's concern, confirmed in the spike.
3. **Channels + WebSockets + Redis** (the old TODO plan). Mature, but adds a
   Redis container and a library layer for a job Postgres already does.
   Rejected: no new running service.
4. **Channels + WebSockets + a third-party Postgres channel layer.** Rejected
   on the spike: the PyPI package duplicated messages and does not recover from
   a dropped connection; Authentik's does not install on Django 6. Both write a
   database row per viewer per broadcast.
5. **Channels + WebSockets, with Channels' in-process layer and our own
   Postgres LISTEN/NOTIFY bridge (chosen).** Each process keeps one LISTEN
   connection and hands every notification to its own in-process groups. Saves
   announce with `pg_notify` inside their own transaction, so Postgres delivers
   only what commits. New dependencies: `channels` and `uvicorn[standard]`
   (WebSocket support). The user chose this after the spike.

## Design

### Pieces

- **A small `realtime` Django app** in `server/` that owns all of this: the
  `announce()` helper, the per-process listener, the WebSocket consumer and its
  routing. Other apps only call `announce()`.
- **ASGI routing** in `server/config/asgi.py`: Channels'
  `ProtocolTypeRouter` sends HTTP to the current Django app unchanged and
  WebSockets to the consumer at **`/api/ws/`**. Under `/api/` so SWAG needs no
  new location block. (My call.)
- **Channel layer:** `channels.layers.InMemoryChannelLayer`. It only ever
  carries messages within one process; the Postgres listener is what crosses
  processes.
- **One shared socket per browser tab** in the web app, which pages subscribe
  through.

### Topics

A topic names one thing a page can watch:

- `division:<tournament_game_id>`: a public competition. The public pages
  already address competitions by division id.
- `registration:<registration_id>`: one private registration.

Topic strings are validated against these two exact shapes. Anything else is
refused.

### Where changes are announced

`announce(topic, **fields)` runs `SELECT pg_notify('realtime', <json>)` on the
current database connection. Inside a transaction, Postgres delivers it only if
the transaction commits; a rollback drops it. No `on_commit` handling is needed.

- **Competitions:** `_record_change` calls
  `announce("division:<id>", revision=<new revision>)` after it bumps the
  revision, **only if the competition is publicly visible**: its tournament is
  published and at least one stage has `published_at`, the same rule as
  `_published_competition_queryset` (`server/competitions/views.py`). That one
  call covers all 33 command paths, including any added later. Publishing a
  stage sets `published_at` before it calls `_record_change`
  (`server/competitions/commands.py` ~line 490), so a competition's first
  publication is announced too. Changes to a competition nobody can see publicly
  are never announced, so a draft's activity and revision never leak.
- **Registrations:** `announce("registration:<id>")` is called next to each of
  the three places that writes a `RegistrationStatusEvent`, and in
  `submit_payment_attempt` and `review_payment_attempt`
  (`server/registrations/services.py`), which change payment state without a
  status event. Today `review_payment_attempt` only runs inside an approval, so
  an approval announces twice in one transaction; Postgres delivers identical
  notifications from one transaction only once, so the submitter still gets one
  message. Project 2 (email) is expected to hook in at the status-event places.

Payloads stay tiny (topic plus revision). They never include names, scores or
statuses; this also keeps them far below Postgres's 8,000-byte NOTIFY limit.

Making a tournament itself published (the `is_published` switch in the
tournaments admin) does not go through `_record_change` and is not announced.
A page that was open before then needs a reload. (My call: rare, and not worth a
second hook.)

### The per-process listener

- Started the first time a WebSocket connects in that process. Exactly one per
  process; a plain check-and-set on the event loop is enough because there is
  no `await` between the check and the set.
- Opens its own psycopg async connection (autocommit), runs `LISTEN realtime`,
  and forwards each notification to the in-process group named by its topic.
- If the connection fails, it waits 1 s and reconnects, forever. **After every
  (re)connect it sends `resync` to every socket in the process**, because
  anything published while it was disconnected was lost.
- Costs one extra Postgres connection per API process.

### The WebSocket protocol

Client → server (JSON):

- `{"type": "subscribe", "topic": "division:12"}`
- `{"type": "subscribe", "topic": "registration:45", "access_token": "<JWT>"}`, or with
  `"registration_access": "<guest credential>"` instead of `access_token`.
- `{"type": "unsubscribe", "topic": "..."}`

Server → client:

- `{"type": "changed", "topic": "division:12", "revision": 318}`
- `{"type": "changed", "topic": "registration:45"}`
- `{"type": "resync"}`: refetch everything currently shown.
- `{"type": "subscribed", "topic": "..."}` or
  `{"type": "denied", "topic": "..."}`

Rules:

- `division:` topics are open to anyone and need only a shape check, with no
  database lookup. Because only publicly visible competitions are ever
  announced, subscribing to an unpublished or nonexistent division simply never
  receives anything, and the reply is the same `subscribed` either way.
- A `registration:` subscribe is checked with the same rule as
  `resolve_private_registration`: a guest credential must match that
  registration, and otherwise a valid JWT must belong to its submitter. That rule
  is refactored so the HTTP views and the consumer share one function rather
  than copying it. A refusal returns `denied` and reveals nothing else; a
  missing registration and an unauthorized one look the same.
- Credentials are checked once, at subscribe time. A token that expires later
  does not cut the subscription. This is safe because messages carry no data:
  the page still refetches through HTTP with its current token.
- Each socket may hold at most 20 topics (my call), and malformed messages
  close the socket.
- Uvicorn's default 20 s ping keeps idle sockets inside SWAG's 240 s timeout.

### Web app

- **One socket module** (`web/src/lib/realtime/`), created lazily on the first
  subscription and shared by every page in the tab. It reconnects with backoff
  (about 1 s rising to 30 s) and resubscribes everything after a reconnect.
- **Refetch, never patch.** On `changed` or `resync`, the page reloads its data
  through the same loader it uses today.
  - **Bracket page** (`tournaments/[slug]/games/[gameId]/bracket`): its load
    registers a dependency key for its division. On `changed` with a revision
    higher than the one shown, or on `resync`, it calls `invalidate` with that
    key. `getCompetitionSnapshot`'s revision check still guarantees a
    consistent snapshot. The page's `unavailable` and `refresh` states
    subscribe too, so a team waiting for the bracket sees it appear when the
    first stage is published.
  - **Account registration page** (`account/registrations/[id]`): refetches
    with `getRegistration` (it loads in `onMount`, not a SvelteKit loader).
  - **Guest view in the registration flow** (`RegistrationPaymentPanel` /
    `RegistrationWizard`): subscribes with its saved credential and refetches
    the registration the same way it does today.
- **Spreading the load.** Before a `changed` refetch, each page waits a random
  0 to 1.5 s, and keeps at most one refetch in flight plus one queued; extra
  messages that arrive meanwhile fold into the queued one. This keeps a burst of
  results from turning into a burst of identical requests per viewer, and keeps
  hundreds of viewers from hitting the API in the same instant. (My call;
  numbers to be tuned in testing.)
- **Connection state.** The bracket page and the registration pages show a
  small, quiet indicator: "Live" when subscribed, "Reconnecting…" otherwise,
  with a manual refresh still available. The page never blocks or hides data
  because the socket is down. Text goes through the existing EN/VI messages.

### Deployment

- Add `channels` and `uvicorn[standard]` to `server/pyproject.toml`. No
  migrations and no new tables.
- No compose changes. No Redis.
- `swag.subdomain.conf` needs no change, because `/api/ws/` falls under
  `/api/`. Confirm the live SWAG instance still uses the default
  `proxy.conf` upgrade headers.
- Vite's dev proxy (if the web dev server proxies `/api`) must also forward
  WebSockets for `/api/ws/`.

### Testing

Covering the checks `docs/TODO.md` Section 6 already lists:

- **Server, per piece:** `announce` inside a committed transaction is delivered
  and inside a rolled-back one is not. This needs a test that really commits
  (`TransactionTestCase`-style), because Django's normal test transaction never
  commits, so NOTIFY never fires.
- **Consumer:** with Channels' `WebsocketCommunicator`: public subscribe works;
  private subscribe with the right JWT, the right guest credential, a wrong one,
  another user's registration, and a nonexistent registration (the last three
  must be indistinguishable); malformed messages; the topic cap.
- **Listener:** reconnect after the connection is killed sends `resync`; only
  one listener per process under concurrent first connections (the bug found in
  `channels-postgres`).
- **Hooks:** a competition command on a public competition produces exactly
  one announcement after commit, and the same command on an unpublished
  competition produces none. Publishing the first stage announces. Each
  registration status path, a proof upload, and an approval that also verifies
  a proof each produce exactly one delivered message.
- **Browser (Playwright, real Django):** two tabs on the bracket page update
  after an organizer records a result in the admin; a tab survives an API
  restart and catches up; the bracket still works with the socket blocked; a
  guest and a signed-in submitter each see their status change; a different user
  sees nothing.
- **Load sanity:** 200 to 500 sockets on one division, a burst of results, and
  the organizer's saves stay responsive.

### Docs to update with the implementation

- `docs/TODO.md` Section 6: replace "Django Channels and ASGI routing" and
  "Redis-backed channel layers" with this design; Section 7's "staging-like
  environment with PostgreSQL, Redis…" drops Redis.

## Left to the builder

- Module and file layout inside the `realtime` app, consumer class choice, and
  exact JSON field names beyond those above.
- Where the listener reads its connection settings (it must use the same
  `DATABASES["default"]` values Django uses).
- Whether the shared registration-access function lives in `permissions.py` or
  the new app.
- Backoff and jitter numbers, and the indicator's exact look, within the rules
  above.
- How the in-process layer's group expiry (24 h by default) is handled for tabs
  left open longer: raise it, or rejoin groups on `resync`.
