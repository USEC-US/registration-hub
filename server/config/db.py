from django.db import connection as django_connection
from psycopg_pool import ConnectionPool


def check_connection(connection):
    """Replace every pooled connection as soon as one turns out to be dead.

    On its own, the pool retries them one by one with growing pauses, so a database
    restart left requests hanging for up to a minute.
    """
    try:
        ConnectionPool.check_connection(connection)
    except Exception:
        connection._pool.drain()
        raise


def release_connection():
    """Return this request's connection to the pool before a wait that needs none.

    The pool is small, so waiting requests that keep theirs would block every page.
    Django takes a new one at the next query.
    """
    if not django_connection.in_atomic_block:
        django_connection.close()
