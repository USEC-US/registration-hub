import json
import time
from collections.abc import Callable

import psycopg
from django.db import connections


def captured_notifications(
    action: Callable[[], object], wait: float = 0.5
) -> list[dict]:
    """Run ``action`` while a separate connection LISTENs, and return what it received."""
    settings = connections["default"].settings_dict
    with psycopg.connect(
        dbname=settings["NAME"],
        user=settings["USER"],
        password=settings["PASSWORD"],
        host=settings["HOST"],
        port=settings["PORT"],
        autocommit=True,
    ) as listener:
        listener.execute("LISTEN realtime")
        action()
        deadline = time.monotonic() + wait
        received = []
        while (remaining := deadline - time.monotonic()) > 0:
            for notify in listener.notifies(timeout=remaining, stop_after=1):
                received.append(json.loads(notify.payload))
        return received
