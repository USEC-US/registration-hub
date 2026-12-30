import time

import psycopg
from django.db import connection
from django.test import TestCase
from psycopg_pool import ConnectionPool


class ConnectionPoolTests(TestCase):
    def test_pool_recovers_quickly_when_every_connection_dies(self):
        database = connection.settings_dict
        params = {
            "dbname": database["NAME"],
            "user": database["USER"],
            "password": database["PASSWORD"],
            "host": database["HOST"],
            "port": database["PORT"],
            "autocommit": True,
        }
        options = {**database["OPTIONS"]["pool"], "min_size": 8}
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
