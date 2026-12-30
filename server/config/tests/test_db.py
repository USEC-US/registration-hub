import time
from unittest.mock import patch

import psycopg
from django.db import connection
from django.test import TestCase
from psycopg_pool import ConnectionPool, PoolTimeout


class ConnectionPoolTests(TestCase):
    def setUp(self):
        database = connection.settings_dict
        self.params = {
            "dbname": database["NAME"],
            "user": database["USER"],
            "password": database["PASSWORD"],
            "host": database["HOST"],
            "port": database["PORT"],
            "autocommit": True,
        }
        self.options = database["OPTIONS"]["pool"]

    def test_pool_recovers_quickly_after_an_outage(self):
        connect = psycopg.Connection.connect
        # The pool retries after 1, 3, 7 and 15 seconds unless it is told to give up.
        back_at = time.monotonic() + 8.5

        def unreachable_at_first(*args, **kwargs):
            if time.monotonic() < back_at:
                raise psycopg.OperationalError("database is down")
            return connect(*args, **kwargs)

        with (
            patch.object(psycopg.Connection, "connect", unreachable_at_first),
            ConnectionPool(kwargs=self.params, open=True, **self.options) as pool,
        ):
            while time.monotonic() < back_at + 15:
                try:
                    pool.putconn(pool.getconn(timeout=0.5))
                    break
                except PoolTimeout:
                    pass
            self.assertLess(time.monotonic() - back_at, 4)

    def test_pool_recovers_quickly_when_every_connection_dies(self):
        params = self.params
        options = {**self.options, "min_size": 8}
        with ConnectionPool(kwargs=params, open=True, **options) as pool:
            pool.wait()
            clients = [pool.getconn() for _ in range(8)]
            pids = [client.info.backend_pid for client in clients]
            for client in clients:
                pool.putconn(client)
            with psycopg.connect(**params) as admin:
                admin.execute(
                    "SELECT pg_terminate_backend(pid, 1000) FROM unnest(%s) pid", [pids]
                )

            started = time.monotonic()
            with pool.connection() as client:
                client.execute("SELECT 1")
            self.assertLess(time.monotonic() - started, 4)
