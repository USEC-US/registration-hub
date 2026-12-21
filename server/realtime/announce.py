import json

from django.db import connection

from realtime.topics import parse_topic


def announce(topic: str, **fields: int) -> None:
    if parse_topic(topic) is None:
        raise ValueError(f"Invalid realtime topic: {topic!r}")
    if "type" in fields or "topic" in fields:
        raise ValueError("Reserved realtime payload field cannot be overridden.")
    payload = json.dumps(
        {"topic": topic, **fields}, separators=(",", ":"), sort_keys=True
    )
    # Postgres delivers a NOTIFY only when its transaction commits, so a rollback sends nothing.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_notify(%s, %s)", ["realtime", payload])
