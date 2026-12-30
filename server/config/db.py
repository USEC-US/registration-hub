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
