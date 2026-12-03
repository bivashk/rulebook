from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from regqa.config import get_settings

_pool: ConnectionPool | None = None
_lock = Lock()


def get_pool() -> ConnectionPool:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ConnectionPool(
                get_settings().database_url,
                min_size=0,
                max_size=get_settings().db_pool_max,
                timeout=3,
                kwargs={"row_factory": dict_row, "connect_timeout": 3},
                open=True,
            )
    return _pool


_publication_connection = ContextVar("publication_connection", default=None)


@contextmanager
def connection():
    if (conn := _publication_connection.get()) is not None:
        yield conn
        return
    with get_pool().connection() as conn:
        yield conn


def close_pool():
    global _pool
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None


@contextmanager
def publication_transaction():
    """Publish a complete reviewed snapshot, including vectors, in one transaction."""
    with connection() as conn:
        token = _publication_connection.set(conn)
        try:
            yield
        finally:
            _publication_connection.reset(token)
