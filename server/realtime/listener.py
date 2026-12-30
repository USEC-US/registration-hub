import asyncio
import json
import logging

import psycopg
from channels.layers import get_channel_layer
from django.db import connections

from realtime.topics import ALL_GROUP, group_name, parse_topic

logger = logging.getLogger(__name__)

_task: asyncio.Task | None = None


def ensure_listener() -> None:
    """Start this process's single LISTEN loop. Call from inside the running loop."""
    global _task
    loop = asyncio.get_running_loop()
    # No await between the check and the assignment, so concurrent connects start one task.
    if _task is None or _task.done() or _task.get_loop() is not loop:
        _task = loop.create_task(_listen_forever())


async def stop_listener() -> None:
    global _task
    task, _task = _task, None
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _listen_forever() -> None:
    while True:
        try:
            await _listen_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning(
                "Realtime listener lost its connection; reconnecting", exc_info=True
            )
            await asyncio.sleep(1)


async def _listen_once() -> None:
    settings = connections["default"].settings_dict
    # The pool is Django's own option. LISTEN needs a connection of its own.
    options = {k: v for k, v in settings["OPTIONS"].items() if k != "pool"}
    layer = get_channel_layer()
    async with await psycopg.AsyncConnection.connect(
        dbname=settings["NAME"],
        user=settings["USER"],
        password=settings["PASSWORD"],
        host=settings["HOST"],
        port=settings["PORT"],
        autocommit=True,
        **options,
    ) as connection:
        await connection.execute("LISTEN realtime")
        # Anything announced while disconnected was lost, so every socket refetches.
        await layer.group_send(ALL_GROUP, {"type": "realtime.resync"})
        async for notify in connection.notifies():
            try:
                payload = json.loads(notify.payload)
                topic = parse_topic(payload.get("topic"))
            except (ValueError, AttributeError):
                topic = None
            if topic is None:
                logger.warning(
                    "Ignoring malformed realtime payload: %r", notify.payload
                )
                continue
            event: dict[str, object] = {"type": "realtime.changed", "topic": topic}
            revision = payload.get("revision")
            if isinstance(revision, int) and not isinstance(revision, bool):
                event["revision"] = revision
            await layer.group_send(group_name(topic), event)
    raise ConnectionError("LISTEN connection closed")
