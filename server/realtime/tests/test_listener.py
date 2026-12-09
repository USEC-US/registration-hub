import asyncio

import pytest
from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.layers import get_channel_layer
from django.db import connection, transaction

from realtime.announce import announce
from realtime.listener import ensure_listener, stop_listener
from realtime.topics import ALL_GROUP, group_name

pytestmark = pytest.mark.django_db(transaction=True)


async def _receive(layer, channel, timeout=2):
    return await asyncio.wait_for(layer.receive(channel), timeout)


@database_sync_to_async
def _commit_announce(topic, **fields):
    with transaction.atomic():
        announce(topic, **fields)


@database_sync_to_async
def _listen_backends():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pid FROM pg_stat_activity"
            " WHERE query = 'LISTEN realtime' AND datname = current_database()"
        )
        return [pid for (pid,) in cursor.fetchall()]


@database_sync_to_async
def _terminate(pid):
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_terminate_backend(%s)", [pid])


def test_listener_forwards_notification_to_group():
    async def run():
        layer = get_channel_layer()
        channel = await layer.new_channel()
        await layer.group_add(group_name("division:7"), channel)
        await layer.group_add(ALL_GROUP, channel)
        try:
            ensure_listener()
            assert await _receive(layer, channel) == {"type": "realtime.resync"}
            await _commit_announce("division:7", revision=4)
            assert await _receive(layer, channel) == {
                "type": "realtime.changed",
                "topic": "division:7",
                "revision": 4,
            }
        finally:
            await stop_listener()

    async_to_sync(run)()


def test_ensure_listener_is_idempotent():
    async def run():
        layer = get_channel_layer()
        channel = await layer.new_channel()
        await layer.group_add(ALL_GROUP, channel)
        try:
            for _ in range(3):
                ensure_listener()
            await _receive(layer, channel)  # connected
            assert len(await _listen_backends()) == 1
        finally:
            await stop_listener()

    async_to_sync(run)()


def test_listener_reconnects_and_resyncs():
    async def run():
        layer = get_channel_layer()
        channel = await layer.new_channel()
        await layer.group_add(ALL_GROUP, channel)
        await layer.group_add(group_name("division:7"), channel)
        try:
            ensure_listener()
            assert await _receive(layer, channel) == {"type": "realtime.resync"}
            (pid,) = await _listen_backends()
            await _terminate(pid)
            assert await _receive(layer, channel, timeout=5) == {
                "type": "realtime.resync"
            }
            await _commit_announce("division:7", revision=9)
            assert (await _receive(layer, channel))["revision"] == 9
        finally:
            await stop_listener()

    async_to_sync(run)()
