"""Hand-run load check: N sockets on one division, M announcements, latency summary.

uv run python e2e/realtime_load.py --url ws://127.0.0.1:8000/api/ws/ --division 1
"""

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402
import websockets  # noqa: E402

django.setup()

from django.db import connection, transaction  # noqa: E402

from realtime.announce import announce  # noqa: E402


def commit_announcement(division: int, revision: int) -> float:
    with transaction.atomic():
        announce(f"division:{division}", revision=revision)
    sent_at = time.monotonic()
    connection.close()
    return sent_at


async def watch(
    url: str, division: int, ready: asyncio.Event, arrivals: dict, index: int
):
    async with websockets.connect(url) as socket:
        await socket.send(
            json.dumps({"type": "subscribe", "topic": f"division:{division}"})
        )
        async for frame in socket:
            message = json.loads(frame)
            if message["type"] == "subscribed":
                arrivals[index] = {}
                ready.set()
            elif message["type"] == "changed":
                arrivals[index][message["revision"]] = time.monotonic()
                if len(arrivals[index]) == arrivals["expected"]:
                    return


async def main(args):
    arrivals: dict = {"expected": args.messages}
    ready = [asyncio.Event() for _ in range(args.sockets)]
    watchers = [
        asyncio.create_task(watch(args.url, args.division, ready[i], arrivals, i))
        for i in range(args.sockets)
    ]
    await asyncio.gather(*(event.wait() for event in ready))
    base = 1_000_000_000  # revisions no real competition reaches
    sent = {}
    for n in range(args.messages):
        sent[base + n] = await asyncio.to_thread(
            commit_announcement, args.division, base + n
        )
        await asyncio.sleep(args.interval)
    # Revisions never repeat in real data, so wait for every socket to see every message.
    await asyncio.wait_for(asyncio.gather(*watchers), timeout=10)
    latencies = [
        (arrived[revision] - sent[revision]) * 1000
        for key, arrived in arrivals.items()
        if key != "expected"
        for revision in sent
        if revision in arrived
    ]
    expected = args.sockets * args.messages
    print(f"received {len(latencies)}/{expected} messages")
    print(f"p50 {statistics.median(latencies):.1f} ms, max {max(latencies):.1f} ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--division", type=int, required=True)
    parser.add_argument("--sockets", type=int, default=300)
    parser.add_argument("--messages", type=int, default=5)
    parser.add_argument("--interval", type=float, default=0.2)
    asyncio.run(main(parser.parse_args()))
