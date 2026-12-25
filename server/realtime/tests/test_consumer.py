import asyncio
import hashlib
from datetime import timedelta
from decimal import Decimal

import pytest
from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.test import Client
from django.utils import timezone

from accounts.tests.factories import create_account
from config.asgi import application
from realtime.listener import stop_listener
from realtime.topics import ALL_GROUP, group_name
from registrations.models import Registration, RegistrationAccess
from tournaments.models import Game, Tournament, TournamentGame

pytestmark = pytest.mark.django_db(transaction=True)

CREDENTIAL = "ab" * 32


@pytest.fixture
def world():
    owner = create_account(email="owner@example.com")
    other = create_account(email="other@example.com")
    tournament = Tournament.objects.create(
        name="Summer", slug="summer", is_published=True
    )
    division = TournamentGame.objects.create(
        tournament=tournament,
        game=Game.objects.create(name="Chess", slug="chess"),
        main_roster_size=1,
        substitute_limit=0,
        registration_opens_at=timezone.now() - timedelta(minutes=1),
        registration_closes_at=timezone.now() + timedelta(days=1),
        fee_amount=Decimal(0),
        fee_currency="VND",
    )
    registration = Registration.objects.create(
        tournament_game=division,
        submitted_by=owner,
        team_name="",
        status=Registration.Status.SUBMITTED,
        fee_amount_snapshot=Decimal(0),
        fee_currency_snapshot="VND",
    )
    RegistrationAccess.objects.create(
        registration=registration,
        credential_hash=hashlib.sha256(CREDENTIAL.encode("ascii")).hexdigest(),
        request_digest="0" * 64,
    )
    return {
        "owner": owner,
        "other": other,
        "registration": registration,
        "tournament": tournament,
        "topic": f"division:{division.pk}",
    }


@pytest.fixture
def divisions(world):
    """More published divisions than one socket may follow."""
    first = world["registration"].tournament_game
    rows = TournamentGame.objects.bulk_create(
        TournamentGame(
            tournament=world["tournament"],
            game=Game.objects.create(name=f"Game {n}", slug=f"game-{n}"),
            main_roster_size=1,
            registration_opens_at=first.registration_opens_at,
            registration_closes_at=first.registration_closes_at,
            fee_amount=Decimal(0),
        )
        for n in range(21)
    )
    return [f"division:{row.pk}" for row in rows]


def run(coro_fn):
    """Run an async test body and always stop the process-wide listener."""

    async def wrapper():
        try:
            await coro_fn()
        finally:
            await stop_listener()

    async_to_sync(wrapper)()


async def connect(*, headers=None):
    if headers is None:
        headers = [(b"origin", b"http://localhost")]
    communicator = WebsocketCommunicator(application, "/api/ws/", headers=headers)
    connected, _ = await communicator.connect()
    assert connected
    return communicator


@database_sync_to_async
def session_headers(user):
    client = Client()
    client.force_login(user)
    cookie = f"sessionid={client.session.session_key}".encode()
    return [(b"origin", b"http://localhost"), (b"cookie", cookie)], client


async def subscribe(communicator, topic, **credentials):
    await communicator.send_json_to(
        {"type": "subscribe", "topic": topic, **credentials}
    )
    # The listener's first resync may arrive before the reply on a fresh connection.
    while (reply := await communicator.receive_json_from(timeout=2))[
        "type"
    ] == "resync":
        pass
    return reply


async def assert_no_change(communicator, timeout=0.3):
    """Nothing but the listener's connect-time resync may arrive."""
    while not await communicator.receive_nothing(timeout=timeout):
        assert (await communicator.receive_json_from()) == {"type": "resync"}


def test_public_subscribe_and_change(world):
    async def body():
        topic = world["topic"]
        communicator = await connect()
        assert await subscribe(communicator, topic) == {
            "type": "subscribed",
            "topic": topic,
        }
        await get_channel_layer().group_send(
            group_name(topic),
            {"type": "realtime.changed", "topic": topic, "revision": 2},
        )
        assert await communicator.receive_json_from() == {
            "type": "changed",
            "topic": topic,
            "revision": 2,
        }
        await communicator.disconnect()

    run(body)


def test_unpublished_and_unknown_divisions_are_denied(world):
    async def body():
        communicator = await connect()
        for topic in (world["topic"], "division:999999"):
            assert await subscribe(communicator, topic) == {
                "type": "denied",
                "topic": topic,
            }
        await communicator.disconnect()

    world["tournament"].is_published = False
    world["tournament"].save()
    run(body)


def test_resync_reaches_every_socket():
    async def body():
        first, second = await connect(), await connect()
        # Let each socket's connect-time resync (from the listener) pass first.
        for communicator in (first, second):
            assert (await communicator.receive_json_from(timeout=3)) == {
                "type": "resync"
            }
        await get_channel_layer().group_send(ALL_GROUP, {"type": "realtime.resync"})
        for communicator in (first, second):
            assert (await communicator.receive_json_from()) == {"type": "resync"}
            await communicator.disconnect()

    run(body)


def test_private_subscribe_with_submitter_session(world):
    async def body():
        topic = f"registration:{world['registration'].pk}"
        headers, _ = await session_headers(world["owner"])
        communicator = await connect(headers=headers)
        assert (await subscribe(communicator, topic))["type"] == "subscribed"
        await communicator.disconnect()

    run(body)


def test_private_subscribe_with_guest_credential(world):
    async def body():
        topic = f"registration:{world['registration'].pk}"
        communicator = await connect()
        reply = await subscribe(communicator, topic, registration_access=CREDENTIAL)
        assert reply == {"type": "subscribed", "topic": topic}
        await communicator.disconnect()

    run(body)


def test_private_denials_are_indistinguishable(world):
    async def body():
        registration_id = world["registration"].pk
        owner, _ = await session_headers(world["owner"])
        other, _ = await session_headers(world["other"])
        cases = [
            (registration_id, other, {}),
            (registration_id, None, {"registration_access": "cd" * 32}),
            (registration_id, None, {"registration_access": "wrong"}),
            # A wrong credential must not fall back to the session.
            (registration_id, owner, {"registration_access": "wrong"}),
            (registration_id, None, {}),
            (registration_id + 1000, owner, {}),
            (registration_id + 1000, None, {"registration_access": CREDENTIAL}),
        ]
        for rid, headers, credentials in cases:
            topic = f"registration:{rid}"
            communicator = await connect(headers=headers)
            assert await subscribe(communicator, topic, **credentials) == {
                "type": "denied",
                "topic": topic,
            }
            await get_channel_layer().group_send(
                group_name(topic), {"type": "realtime.changed", "topic": topic}
            )
            await assert_no_change(communicator)
            await communicator.disconnect()

    run(body)


def test_topic_cap(divisions):
    async def body():
        communicator = await connect()
        for topic in divisions[:20]:
            assert (await subscribe(communicator, topic))["type"] == "subscribed"
        assert await subscribe(communicator, divisions[20]) == {
            "type": "denied",
            "topic": divisions[20],
        }
        await communicator.disconnect()

    run(body)


@pytest.mark.parametrize(
    "frame",
    [
        "not json",
        "[1, 2]",
        '{"type": "explode"}',
        '{"type": "subscribe", "topic": "stage:1"}',
        '{"type": "subscribe"}',
    ],
)
def test_malformed_messages_close_4400(frame):
    async def body():
        communicator = await connect()
        await communicator.send_to(text_data=frame)
        while True:
            output = await communicator.receive_output(timeout=3)
            if output["type"] == "websocket.close":
                assert output["code"] == 4400
                return

    run(body)


def test_unsubscribe_stops_delivery(world):
    async def body():
        topic = world["topic"]
        communicator = await connect()
        await subscribe(communicator, topic)
        await communicator.send_json_to({"type": "unsubscribe", "topic": topic})
        await asyncio.sleep(0.1)
        await get_channel_layer().group_send(
            group_name(topic),
            {"type": "realtime.changed", "topic": topic},
        )
        await assert_no_change(communicator)
        await communicator.disconnect()

    run(body)


def test_binary_frame_closes_4400():
    async def body():
        communicator = await connect()
        await communicator.send_to(bytes_data=b"\x00\x01")
        while True:
            output = await communicator.receive_output(timeout=3)
            if output["type"] == "websocket.close":
                assert output["code"] == 4400
                return

    run(body)


def test_rejects_missing_or_untrusted_origin():
    async def body():
        for headers in (
            [],
            *(
                [(b"origin", origin)]
                for origin in (
                    b"https://evil.example",
                    b"http://127.0.0.1:4175.evil.example",
                    b"http://localhost:9999",
                    b"http://user@localhost",
                    b"http://[",
                )
            ),
        ):
            communicator = WebsocketCommunicator(
                application, "/api/ws/", headers=headers
            )
            connected, code = await communicator.connect()
            assert not connected
            assert code == 4403

    run(body)


def test_oversized_frame_closes_4400():
    async def body():
        communicator = await connect()
        await communicator.send_to(
            text_data='{"type":"subscribe","pad":"' + "a" * 5000 + '"}'
        )
        while True:
            output = await communicator.receive_output(timeout=3)
            if output["type"] == "websocket.close":
                assert output["code"] == 4400
                return

    run(body)


def test_repeated_private_denials_close_4429(world):
    async def body():
        topic = f"registration:{world['registration'].pk}"
        communicator = await connect()
        for _ in range(5):
            assert await subscribe(
                communicator, topic, registration_access="cd" * 32
            ) == {"type": "denied", "topic": topic}
        while True:
            output = await communicator.receive_output(timeout=3)
            if output["type"] == "websocket.close":
                assert output["code"] == 4429
                return

    run(body)


def test_ended_session_notifies_client_and_stops_private_changes(world):
    async def body():
        topic = f"registration:{world['registration'].pk}"
        headers, client = await session_headers(world["owner"])
        communicator = await connect(headers=headers)
        assert (await subscribe(communicator, topic))["type"] == "subscribed"
        await database_sync_to_async(client.logout)()
        await get_channel_layer().group_send(
            group_name(topic),
            {"type": "realtime.changed", "topic": topic},
        )
        while (msg := await communicator.receive_json_from(timeout=2))[
            "type"
        ] == "resync":
            pass
        assert msg == {"type": "expired", "topic": topic}
        await get_channel_layer().group_send(
            group_name(topic),
            {"type": "realtime.changed", "topic": topic},
        )
        await assert_no_change(communicator)
        await communicator.disconnect()

    run(body)


def test_announce_rejects_reserved_payload_keys():
    from realtime.announce import announce

    with pytest.raises(ValueError, match="Reserved realtime payload field"):
        announce("division:1", type=1)
