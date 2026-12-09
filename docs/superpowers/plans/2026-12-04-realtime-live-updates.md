# Realtime Live Updates Implementation Plan

Status: Approved

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Public brackets and a submitter's own registration status update in open pages without reloading.

**Architecture:** A new `server/realtime` Django app. Saves call `announce()` (a transactional `pg_notify`). One Postgres listener per API process forwards notifications to Channels' in-process layer. A WebSocket consumer at `/api/ws/` delivers "changed" nudges; pages refetch through the existing HTTP API.

**Tech Stack:** Django 6.0.7, Channels 4.3, uvicorn[standard], psycopg 3 async, PostgreSQL 18; SvelteKit (Svelte 5 runes), Vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-04-realtime-live-updates-design.md`

## Global Constraints

- New Python dependencies: exactly `channels>=4.3` and `uvicorn[standard]` (replacing plain `uvicorn`). No Redis, no third-party channel layer, no new tables or migrations.
- Channel layer: `channels.layers.InMemoryChannelLayer` with `group_expiry` 604800 (7 days, my call for the spec's open question).
- WebSocket path: `/api/ws/`.
- Topics are exactly `division:<int>` or `registration:<int>`. Channels group name = topic with `:` replaced by `.`; the all-sockets group is `realtime.all`.
- NOTIFY channel name: `realtime`. Payload: `json.dumps({"topic": topic, **fields}, separators=(",", ":"), sort_keys=True)`. It never contains names, scores or statuses.
- At most 20 topics per socket. Malformed client messages close the socket with code 4400.
- Client refetch jitter: random 0–1500 ms; at most one refetch in flight plus one queued.
- Socket reconnect backoff: 1 s doubling to a 30 s cap.
- UI copy (EN / VI): `realtime_live` "Live" / "Trực tiếp"; `realtime_reconnecting` "Reconnecting…" / "Đang kết nối lại…".
- Work on a feature branch (`feat/realtime-live-updates`), never on `main`.

## Review Focus

1. **A tab that was open before the competition's first publication.** Expect the bracket to appear once the first stage is published. Test: Task 6 `bracket page subscribes while unavailable`.
2. **An access token that expires while the account page stays open, then the socket reconnects.** Expect the page to keep working and show "Reconnecting…" rather than error, because the subscribe is denied. Test: Task 5 `denied subscription reports not live`.
3. **Two quick results in one second on match day.** Expect at most two refetches per page, not one per message. Test: Task 5 `refetcher folds bursts`.
4. **Postgres restarts or drops the listener connection mid-event.** Expect every open page to refetch once it is back. Test: Task 1 `test_listener_reconnects_and_resyncs`.
5. **An approval that also verifies a payment proof.** Expect exactly one message to the submitter. Test: Task 3 `test_approval_with_proof_delivers_one_message`.

---

## File Structure

- `server/realtime/__init__.py`, `apps.py`: the app.
- `server/realtime/topics.py`: topic parsing and group names (pure functions).
- `server/realtime/announce.py`: `announce()`, the only thing other apps import.
- `server/realtime/listener.py`: the per-process LISTEN loop.
- `server/realtime/consumers.py`: the WebSocket consumer.
- `server/realtime/routing.py`: `websocket_urlpatterns`.
- `server/realtime/tests/`: tests plus `notifications.py` (a test helper that captures real NOTIFYs).
- `server/config/asgi.py`, `server/config/settings.py`: wiring.
- `server/registrations/permissions.py`: shared registration-access rule.
- `server/competitions/command_support.py`, `server/registrations/services.py`, `server/registrations/reservations.py`: the hooks.
- `web/src/lib/realtime/socket.svelte.ts`: the shared socket, `subscribe()` and `createRefetcher()`.
- `web/src/lib/components/realtime/LiveIndicator.svelte`: the status badge.
- Page wiring: the bracket route, `RegistrationPaymentPanel.svelte`, `account/registrations/[id]/+page.svelte`.

---

### Task 1: Realtime core: topics, announce, listener

**Files:**
- Modify: `server/pyproject.toml` (deps), `server/uv.lock` (via `uv add`), `server/config/settings.py`
- Create: `server/realtime/__init__.py`, `server/realtime/apps.py`, `server/realtime/topics.py`, `server/realtime/announce.py`, `server/realtime/listener.py`
- Create: `server/realtime/tests/__init__.py`, `server/realtime/tests/notifications.py`, `server/realtime/tests/test_topics.py`, `server/realtime/tests/test_announce.py`, `server/realtime/tests/test_listener.py`

**Interfaces:**
- Produces:
  - `realtime.topics.parse_topic(topic: object) -> str | None`: returns the topic if it matches `division:<int>` or `registration:<int>` (int has no sign and no leading zeros, at most 18 digits), else `None`.
  - `realtime.topics.group_name(topic: str) -> str`, and the constant `ALL_GROUP = "realtime.all"`.
  - `realtime.announce.announce(topic: str, **fields: int) -> None`: runs `SELECT pg_notify('realtime', <payload>)` on `django.db.connection`. Raises `ValueError` for an invalid topic.
  - `realtime.listener.ensure_listener() -> None` (call from inside a running loop) and `async realtime.listener.stop_listener() -> None`.
  - Layer messages: `{"type": "realtime.changed", "topic": str, ...fields}` sent to `group_name(topic)`; `{"type": "realtime.resync"}` sent to `ALL_GROUP`.
  - Test helper: `realtime.tests.notifications.captured_notifications(action: Callable[[], object], wait: float = 0.5) -> list[dict]`. It opens its own psycopg connection to `connections["default"].settings_dict`, runs `LISTEN realtime`, calls `action()`, collects notifications for `wait` seconds and returns the decoded payloads.

- [x] **Step 1: Create the branch and add dependencies**

Run: `git switch -c feat/realtime-live-updates && cd server && uv add 'channels>=4.3' 'uvicorn[standard]>=0.53.0'`
Expected: `pyproject.toml` lists `channels` and `uvicorn[standard]`; `uv run python -c "import channels, websockets"` succeeds.

- [x] **Step 2: Write failing tests**

`test_topics.py`:
```python
@pytest.mark.parametrize("topic", ["division:1", "registration:45", "division:123456789012345678"])
def test_valid_topics(topic):
    assert parse_topic(topic) == topic

@pytest.mark.parametrize("topic", ["division:", "division:01", "division:-1", "stage:1",
    "division:1 ", "registration:1:2", 12, None, "division:1234567890123456789"])
def test_invalid_topics(topic):
    assert parse_topic(topic) is None

def test_group_name():
    assert group_name("division:12") == "division.12"
```

`test_announce.py` (all `@pytest.mark.django_db(transaction=True)`):
```python
def test_committed_announce_is_delivered():
    def act():
        with transaction.atomic():
            announce("division:7", revision=3)
    assert captured_notifications(act) == [{"topic": "division:7", "revision": 3}]

def test_rolled_back_announce_is_not_delivered():
    def act():
        with transaction.atomic():
            announce("division:7", revision=3)
            transaction.set_rollback(True)
    assert captured_notifications(act) == []

def test_identical_announcements_in_one_transaction_deliver_once():
    def act():
        with transaction.atomic():
            announce("registration:5")
            announce("registration:5")
    assert captured_notifications(act) == [{"topic": "registration:5"}]

def test_invalid_topic_is_refused():
    with pytest.raises(ValueError):
        announce("stage:1")
```

`test_listener.py` (`django_db(transaction=True)`; each test body runs through `async_to_sync`; DB work inside it uses `database_sync_to_async`; each test ends with `await stop_listener()`):
- `test_listener_forwards_notification_to_group`: add a fresh layer channel to `group_name("division:7")`, call `ensure_listener()`, receive the `realtime.resync` the connect sends (subscribe to `ALL_GROUP` too), commit `announce("division:7", revision=4)`, then assert the layer receive (timeout 2 s) equals `{"type": "realtime.changed", "topic": "division:7", "revision": 4}`.
- `test_ensure_listener_is_idempotent`: call `ensure_listener()` three times in a row; assert exactly one backend in `pg_stat_activity` has `query = 'LISTEN realtime'` for the test database.
- `test_listener_reconnects_and_resyncs`: with a channel in `ALL_GROUP`, start the listener and drain its first resync. Run `pg_terminate_backend` on the LISTEN backend, and assert a second `realtime.resync` arrives within 5 s. Then a committed announce is still delivered.

- [x] **Step 3: Run tests to verify they fail**

Run: `cd server && uv run pytest realtime -p no:xdist -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'realtime'`.

- [x] **Step 4: Implement the app**

- `settings.py`: add `"channels"` and `"realtime"` to `INSTALLED_APPS` (after `"competitions"`). Add `ASGI_APPLICATION = "config.asgi.application"` and `CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer", "CONFIG": {"group_expiry": 604800}}}`.
- `announce.py`: validate with `parse_topic`, then one `cursor.execute("SELECT pg_notify(%s, %s)", ["realtime", payload])`. Comment the one why: delivery happens only on commit.
- `listener.py`: a module-global task.
  - `ensure_listener()` creates the task when it is `None`, done, or bound to a different loop than `asyncio.get_running_loop()`. There must be no `await` between the check and the assignment.
  - The task loops forever:
    1. Connect with `psycopg.AsyncConnection.connect(autocommit=True, ...)`, using `connections["default"].settings_dict` NAME/USER/PASSWORD/HOST/PORT. Read them on each connect, because tests swap NAME.
    2. Run `LISTEN realtime`.
    3. `group_send(ALL_GROUP, {"type": "realtime.resync"})`.
    4. For each notify, decode the JSON. Skip and log payloads that fail `parse_topic`. `group_send(group_name(topic), {"type": "realtime.changed", **payload})`.
    5. On any non-cancellation exception, log a warning, sleep 1 s and reconnect.
  - `stop_listener()` cancels and awaits the task, then resets the global.

- [x] **Step 5: Run tests to verify they pass**

Run: `cd server && uv run pytest realtime -q && uv run ruff check realtime && uv run ruff format --check realtime`
Expected: all pass (also under xdist, because each worker has its own test database and so its own NOTIFY namespace).

- [x] **Step 6: Commit**

```bash
git add server/pyproject.toml server/uv.lock server/config/settings.py server/realtime
git commit -m "feat(realtime): add transactional announce and per-process Postgres listener"
```

---

### Task 2: WebSocket consumer, routing and private access

**Files:**
- Create: `server/realtime/consumers.py`, `server/realtime/routing.py`, `server/realtime/tests/test_consumer.py`
- Modify: `server/config/asgi.py`, `server/registrations/permissions.py`

**Interfaces:**
- Consumes: `parse_topic`, `group_name`, `ALL_GROUP`, `ensure_listener` (Task 1).
- Produces:
  - `registrations.permissions.authorize_registration(registration_id: int, *, credential: str | None, user) -> Registration`. It raises `Http404` on any failure: wrong or malformed credential, anonymous user, not the submitter, missing registration. `resolve_private_registration(request, registration_id)` keeps its behavior and return value, and now calls it. A supplied credential still never falls back to the JWT.
  - `realtime.consumers.RealtimeConsumer` (an `AsyncJsonWebsocketConsumer`). `realtime.routing.websocket_urlpatterns = [path("api/ws/", RealtimeConsumer.as_asgi())]`.
  - The wire protocol, exactly as the spec's "The WebSocket protocol" section.

- [x] **Step 1: Write failing tests**

`test_consumer.py`: drive `config.asgi.application` with `channels.testing.WebsocketCommunicator(application, "/api/ws/")` inside `async_to_sync`, under `django_db(transaction=True)`. Fixtures come from the existing factories (`accounts.tests.factories.create_account`; build registrations the way `registrations/tests` already does, including a `RegistrationAccess` for the guest case).
- `test_public_subscribe_and_change`: send `{"type":"subscribe","topic":"division:9"}`; expect `{"type":"subscribed","topic":"division:9"}`. Then `group_send(group_name("division:9"), {"type":"realtime.changed","topic":"division:9","revision":2})`; expect `{"type":"changed","topic":"division:9","revision":2}`.
- `test_resync_reaches_every_socket`: two communicators; a `group_send(ALL_GROUP, {"type":"realtime.resync"})` reaches both as `{"type":"resync"}`.
- `test_private_subscribe_with_submitter_jwt`: use `str(AccessToken.for_user(owner))`; expect `subscribed`.
- `test_private_subscribe_with_guest_credential`: use the raw credential matching the registration; expect `subscribed`.
- `test_private_denials_are_indistinguishable`: another user's JWT, an invalid JWT string, a wrong credential, no credentials, and a nonexistent registration id. Each reply must equal `{"type":"denied","topic":<topic>}` exactly, and afterwards a `group_send` to that topic delivers nothing within 0.3 s.
- `test_topic_cap`: 20 distinct public subscribes succeed; the 21st gets `denied`.
- `test_malformed_messages_close_4400`: non-JSON text, a JSON list, an unknown `type`, and an invalid topic shape on subscribe. Each closes with code 4400.
- `test_unsubscribe_stops_delivery`.
- Keep existing behavior: `registrations/tests` for `resolve_private_registration` still pass unchanged.

- [x] **Step 2: Run tests to verify they fail**

Run: `cd server && uv run pytest realtime/tests/test_consumer.py -q`
Expected: FAIL (`ImportError` / no `websocket` route).

- [x] **Step 3: Implement**

- `asgi.py`: build the Django app first (`get_asgi_application()`), then `ProtocolTypeRouter({"http": django_app, "websocket": URLRouter(websocket_urlpatterns)})`. Import `realtime.routing` after Django is set up.
- `authorize_registration`: move the body of `resolve_private_registration` into it. Credential path: `resolve_registration_access(credential, registration_id=...)`. Also map `ValidationError` from `hash_credential` (malformed credential) to `Http404`, because the HTTP path relied on the exception handler for that.
- Consumer behavior:
  - On connect: `ensure_listener()`, join `ALL_GROUP`, accept.
  - On subscribe, a public topic is joined after its shape check.
  - A private subscribe runs the auth check in `database_sync_to_async`:
    - `access_token`: `JWTAuthentication().get_validated_token(raw)` then `.get_user(validated)`.
    - `registration_access`: passed as the credential.
    - Any exception means `denied`.
  - Remember the joined topics. On disconnect, discard every group.
  - Handler `realtime_changed` sends `{"type":"changed","topic":...}` plus `revision` when present. Handler `realtime_resync` sends `{"type":"resync"}`.

- [x] **Step 4: Run tests to verify they pass**

Run: `cd server && uv run pytest realtime registrations -q && uv run ruff check . && uv run ruff format --check .`
Expected: all pass.

- [x] **Step 5: Commit**

```bash
git add server/config/asgi.py server/realtime server/registrations/permissions.py
git commit -m "feat(realtime): serve read-only WebSocket subscriptions at /api/ws/"
```

---

### Task 3: Announce from competition and registration saves

**Files:**
- Modify: `server/competitions/command_support.py` (`_record_change`, ~line 42), `server/registrations/services.py` (`submit_registration` ~342, `submit_payment_attempt` ~593, `review_payment_attempt` ~666, `_transition_registration` ~538), `server/registrations/reservations.py` (`expire_due_registrations` ~90)
- Create: `server/competitions/tests/test_realtime_announce.py`, `server/registrations/tests/test_realtime_announce.py`

**Interfaces:**
- Consumes: `announce` (Task 1); `captured_notifications` (Task 1 test helper).
- Produces: `competitions.command_support._is_publicly_visible(competition: Competition) -> bool`. It is true when `competition.tournament_game.tournament.is_published` and some stage has `published_at` set, the same rule as `_published_competition_queryset`.

- [x] **Step 1: Write failing tests** (all `django_db(transaction=True)`; build fixtures the way `competitions/tests/test_concurrency.py` and `registrations/tests/test_services.py` do)

Competitions:
- `test_publishing_first_stage_announces`: `publish_draw` on a published tournament gives `captured == [{"topic": f"division:{tg.id}", "revision": competition.revision}]`.
- `test_public_result_announces_once`: `finalize_match` on a published competition delivers exactly one payload with the new revision.
- `test_unpublished_tournament_never_announces`: the same commands on a tournament with `is_published=False` deliver `[]`.
- `test_draft_competition_never_announces`: a change before any stage is published (for example `configure_elimination`) delivers `[]`.
- `test_rolled_back_result_never_announces`: `finalize_match` on a public competition inside an outer `transaction.atomic()` that then calls `transaction.set_rollback(True)` delivers `[]`.

Registrations (`topic = f"registration:{registration.id}"`, all expect `[{"topic": topic}]`):
- `test_submit_registration_announces`
- `test_start_review_and_reject_announce` (one each)
- `test_approval_with_proof_delivers_one_message`: a paid registration with a PENDING proof, then `approve_registration` (which calls `review_payment_attempt` inside), gives exactly one payload.
- `test_payment_proof_upload_announces`
- `test_expiry_announces`: expiring via `expire_due_registrations` announces each expired registration once.

- [x] **Step 2: Run tests to verify they fail**

Run: `cd server && uv run pytest competitions/tests/test_realtime_announce.py registrations/tests/test_realtime_announce.py -q`
Expected: FAIL (nothing captured).

- [x] **Step 3: Implement**

- `_record_change`: after the `competition.save(...)`, `if _is_publicly_visible(competition): announce(f"division:{competition.tournament_game_id}", revision=competition.revision)`.
- Registrations: `announce(f"registration:{registration.pk}")` right after each `RegistrationStatusEvent.objects.create(...)` in `submit_registration`, `_transition_registration` and `expire_due_registrations`, and right after the attempt is saved in `submit_payment_attempt` and `review_payment_attempt`. `dev_seed.py` is left alone; its announcements are harmless.

- [x] **Step 4: Run tests to verify they pass, plus the full server suite**

Run: `cd server && uv run pytest -q && uv run ruff check . && uv run ruff format --check .`
Expected: all pass, with no change in existing test counts other than the new tests.

- [x] **Step 5: Commit**

```bash
git add server/competitions server/registrations
git commit -m "feat(realtime): announce public competition and registration changes"
```

---

### Task 4: Run the API under uvicorn everywhere

**Files:**
- Modify: `server/mise.toml` (dev task, line 9), `server/e2e/serve.py` (~line 548), `docs/TODO.md` (Section 6, and Section 7's staging line)

**Interfaces:**
- Produces: dev and e2e servers that accept WebSockets on the same host and port as today (dev `127.0.0.1:8000`, e2e `127.0.0.1:8015`).

- [x] **Step 1: Switch the servers**

- `server/mise.toml` dev task: `uv run uvicorn config.asgi:application --reload --host 127.0.0.1 --port 8000`.
- `e2e/serve.py`: replace `call_command("runserver", ...)` with `uvicorn.run("config.asgi:application", host="127.0.0.1", port=8015, log_level="warning")`.
  - Keep the existing `try/finally` teardown.
  - Check that `SIGTERM` still reaches the `finally` block (uvicorn installs its own handlers). If it doesn't, run `uvicorn.Server(config).run()` and keep the file's own signal handling.
- Static files: if the e2e journeys load `/admin/` CSS through `runserver`'s static serving, confirm `servestatic` serves them under uvicorn, or keep `STATICFILES` serving equivalent.

- [x] **Step 2: Verify**

Run: `cd web && npx playwright test -c playwright.django.config.ts`
Expected: the existing journeys (`admin-bracket`, `bracket`, `registration`, `tft`) pass exactly as before.

Run: `cd server && mise run dev` (or the task's name), then from another shell `uv run python -c "import asyncio, websockets; asyncio.run(websockets.connect('ws://127.0.0.1:8000/api/ws/'))"`.
Expected: connects without error.

- [x] **Step 3: Update TODO**

In `docs/TODO.md` Section 6:
- Replace the two lines "Add Django Channels and ASGI routing" and "Add Redis-backed channel layers" with one line linking the spec: "Django Channels WebSockets at `/api/ws/`, with a Postgres LISTEN/NOTIFY bridge; no Redis".
- Leave the other items for Tasks 5–7 to tick.

In Section 7, drop "Redis" from the staging-environment line.

- [x] **Step 4: Commit**

```bash
git add server/mise.toml server/e2e/serve.py docs/TODO.md
git commit -m "chore(realtime): serve dev and e2e API through uvicorn for WebSockets"
```

---

### Task 5: Web socket module and live indicator

**Files:**
- Modify: `web/src/lib/api/client.ts` (export `getDefaultApiBaseUrl`), `web/messages/en.json`, `web/messages/vi.json`
- Create: `web/src/lib/realtime/socket.svelte.ts`, `web/src/lib/realtime/socket.test.ts`, `web/src/lib/components/realtime/LiveIndicator.svelte`, `web/src/lib/components/realtime/LiveIndicator.svelte.spec.ts`

**Interfaces:**
- Consumes: `RegistrationAccessOptions` from `$lib/api/registrations`.
- Produces:
  ```ts
  export type RealtimeAuth = RegistrationAccessOptions;
  export type RealtimeEvent =
    | { type: 'changed'; topic: string; revision?: number }
    | { type: 'resync' }
    | { type: 'status'; live: boolean };
  export function subscribe(
    topic: string,
    onEvent: (event: RealtimeEvent) => void,
    auth?: () => RealtimeAuth | null
  ): () => void;
  export function createRefetcher(run: () => Promise<void>, maxDelayMs?: number): () => void;
  export function realtimeUrl(apiBaseUrl: string): string; // http→ws, https→wss, + '/ws/'
  ```
  `LiveIndicator.svelte` props: `{ live: boolean }`.

- [x] **Step 1: Write failing tests**

`socket.test.ts` (node project). Stub `globalThis.WebSocket` with a fake that records sent frames and lets the test open, close and deliver messages. Use `vi.useFakeTimers()`.
- `realtimeUrl('http://127.0.0.1:8015/api') === 'ws://127.0.0.1:8015/api/ws/'` and `realtimeUrl('https://x.test/api') === 'wss://x.test/api/ws/'`.
- `one socket for many subscribers`: two `subscribe` calls construct one `WebSocket` and send two subscribe frames.
- `private subscribe sends credentials`: `subscribe('registration:4', fn, () => ({ credential: 'c' }))` sends `{type:'subscribe',topic:'registration:4',registration_access:'c'}`. With `{accessToken:'t'}` it sends `access_token:'t'`. `auth` returning `null` sends nothing and emits `{type:'status',live:false}`.
- `subscribed emits live and resync`: the server reply `subscribed` makes the listener receive `{type:'status',live:true}` and then `{type:'resync'}`, in that order.
- `changed and resync are routed by topic`: `changed` for topic A reaches only A's listener; `resync` reaches all.
- `denied subscription reports not live`.
- `reconnects with backoff and resubscribes`: after a close, listeners get `{type:'status',live:false}`. The next socket opens after 1000 ms, then 2000, 4000 … capped at 30000. A successful `subscribed` resets the backoff. Auth is re-read on each resubscribe.
- `last unsubscribe closes the socket`, and an unsubscribe frame is sent for remaining-socket cases.
- `refetcher folds bursts`: calling the refetcher 5 times within 100 ms runs `run` at most twice (once in flight plus one queued), and the first run starts within 1500 ms.

`LiveIndicator.svelte.spec.ts` (client project): `live=true` renders "Live" in a `role="status"` element; `live=false` renders "Reconnecting…".

- [x] **Step 2: Run tests to verify they fail**

Run: `cd web && npx vitest run src/lib/realtime src/lib/components/realtime`
Expected: FAIL (modules missing).

- [x] **Step 3: Implement**

- `socket.svelte.ts` uses one lazily created socket per tab. Its URL is `realtimeUrl(getDefaultApiBaseUrl())`. Malformed server frames are ignored.
- `createRefetcher`: on a call, if idle, start a timer of `Math.random() * maxDelayMs` and then `run()`. While a run is pending or running, mark one queued run. When `run` settles, start the queued one (with a new jitter). Errors from `run` are swallowed, because the page shows its own errors.
- `LiveIndicator` reuses the existing `Badge` component (`$lib/components/ui/badge`) with a muted variant.
- Add the two message keys to `en.json` and `vi.json` with the values in Global Constraints.

- [x] **Step 4: Run tests to verify they pass, plus checks**

Run: `cd web && npx vitest run src/lib/realtime src/lib/components/realtime && npm run check && npm run lint`
Expected: all pass, with 0 Svelte-check errors.

- [x] **Step 5: Commit**

```bash
git add web/src/lib/api/client.ts web/src/lib/realtime web/src/lib/components/realtime web/messages
git commit -m "feat(realtime): add shared WebSocket subscriptions and live indicator"
```

---

### Task 6: Wire the bracket and registration pages

**Files:**
- Modify: `web/src/lib/api/competitions.ts`, `web/src/routes/tournaments/[slug]/games/[gameId]/bracket/+page.ts`, `.../bracket/+page.svelte`, `web/src/lib/components/registrations/RegistrationPaymentPanel.svelte`, `web/src/routes/account/registrations/[id]/+page.svelte`
- Test: `web/src/routes/bracket-page.svelte.spec.ts`, `web/src/routes/registration-payment.svelte.spec.ts`, `web/src/routes/registration-pages.svelte.spec.ts` (extend the existing files)

**Interfaces:**
- Consumes: `subscribe`, `createRefetcher`, `RealtimeEvent` (Task 5); `LiveIndicator` (Task 5).
- Produces: `competitionDependency(gameId: number): string` returning `` `app:competition:${gameId}` ``, exported from `web/src/lib/api/competitions.ts` (SvelteKit rejects non-underscore extra exports from `+page.ts`).

- [x] **Step 1: Write failing tests** (mock `$lib/realtime/socket.svelte` with `vi.mock`; capture the `onEvent` passed to `subscribe`)

Bracket:
- `bracket page subscribes to its division`: `subscribe` is called with `division:<gameId>`.
- `newer revision invalidates`: `onEvent({type:'changed',topic,revision: current + 1})` leads to `invalidate(competitionDependency(gameId))` via the refetcher. `revision <= current` does nothing.
- `resync invalidates`.
- `bracket page subscribes while unavailable`: in the `unavailable` and `refresh` states it still subscribes, and `changed` invalidates.
- `shows live indicator`: `status` events toggle "Live" / "Reconnecting…".
- Unsubscribes on destroy.

Payment panel:
- Subscribes to `registration:<id>` with an `auth` getter returning its `authority`.
- `changed` and `resync` call the existing `refresh()`. Shows `LiveIndicator`.

Account registration page:
- Subscribes to `registration:<id>` with `() => { const t = getAccessToken(); return t ? { accessToken: t } : null; }`.
- `changed` calls `refreshRegistration()`. Shows `LiveIndicator`.

- [x] **Step 2: Run tests to verify they fail**

Run: `cd web && npx vitest run src/routes/bracket-page.svelte.spec.ts src/routes/registration-payment.svelte.spec.ts src/routes/registration-pages.svelte.spec.ts`
Expected: the new cases FAIL.

- [x] **Step 3: Implement**

- Bracket `+page.ts`: add `depends` to the load arguments and call `depends(competitionDependency(gameId))` before fetching. Valid ids only; the invalid-id early return stays.
- Bracket `+page.svelte`:
  - Subscribe in `onMount` (or an `$effect` keyed on `data.gameId`), with refetch `() => invalidate(competitionDependency(data.gameId))` through `createRefetcher`.
  - Place `LiveIndicator` near the page title.
  - The existing manual-refresh state remains.
- Payment panel and account page: subscribe in `onMount`, unsubscribe in its cleanup, refetch through `createRefetcher` wrapping the existing refresh functions, and place `LiveIndicator` beside the status heading.

- [x] **Step 4: Run tests to verify they pass, plus the full web suite**

Run: `cd web && npx vitest run && npm run check && npm run lint`
Expected: all pass.

- [x] **Step 5: Commit**

```bash
git add web/src
git commit -m "feat(realtime): live bracket and registration status pages"
```

---

### Task 7: End-to-end journeys and load check

**Files:**
- Create: `web/e2e/django/realtime.spec.ts`, `server/e2e/realtime_load.py`
- Modify: `server/e2e/serve.py` / `server/e2e/fixtures.py` only if a needed fixture is missing; `docs/TODO.md` Section 6 checkboxes

**Interfaces:**
- Consumes: everything above; existing e2e fixtures and helpers in `web/e2e/django/*.spec.ts` (sign-in, admin result entry as used in `admin-bracket.spec.ts`).

- [x] **Step 1: Write the journeys** (`realtime.spec.ts`, real Django via `playwright.django.config.ts`)

- `two bracket tabs update after an admin result`: open the public bracket for a seeded published competition in two pages. In a third page, as organizer, record a result through the admin (reuse the `admin-bracket.spec.ts` steps). Both bracket pages show the new score without `reload()`, within 5 s. Each page shows "Live".
- `bracket works with the socket blocked`: `page.routeWebSocket(/\/api\/ws\//, ws => ws.close())`. The bracket renders fully and shows "Reconnecting…"; a manual reload still shows new data.
- `submitter sees approval live`: a signed-in submitter has `/account/registrations/<id>` open; the organizer approves it in the admin; the status changes to Approved without a reload.
- `guest sees approval live`: same, on the guest `registrations/<id>/payment` page using the saved credential.
- `another user sees nothing`: a second account's socket subscribing to the first user's registration receives `denied` (check from the page with `page.evaluate` opening a raw WebSocket).

- [x] **Step 2: Run them**

Run: `cd web && npx playwright test -c playwright.django.config.ts`
Expected: the new and existing journeys all pass.

- [x] **Step 3: Load sanity** (`server/e2e/realtime_load.py`, run by hand, not in CI)

The script opens N sockets (default 300) to `division:<id>` on a given URL with `websockets`, triggers M announcements (default 5, 200 ms apart) by committing `announce()` through Django, and prints received counts and p50/max latency.

Run: `cd server && uv run python e2e/realtime_load.py --url ws://127.0.0.1:8000/api/ws/ --division <id>` against the dev server, while recording a result in the admin at the same time.
Expected: every socket gets every message, max latency under 1 s, and the admin save stays as fast as without sockets (note the numbers in the PR description).

- [x] **Step 4: Tick TODO and commit**

Tick the Section 6 items now covered (broadcasts, read-only sockets, snapshot reload, tests, connection states). Tick the Section 7 "realtime journeys" note.

```bash
git add web/e2e/django/realtime.spec.ts server/e2e docs/TODO.md
git commit -m "test(realtime): cover live bracket and registration journeys"
```
