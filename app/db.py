"""Database connection for the Cinderhaven Data Platform (Postgres).

Fork-safe connection pool: each PID gets its own ThreadedConnectionPool so
gunicorn pre-fork workers don't share sockets. All callers use the
``get_conn()`` context manager which guarantees connections are returned.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager

import psycopg2
import psycopg2.extensions
import psycopg2.pool

logger = logging.getLogger(__name__)

# ============================================================
# Decimal -> float typecast (registered per-pool creation)
# ============================================================

DEC2FLOAT = psycopg2.extensions.new_type(
    psycopg2.extensions.DECIMAL.values,
    'DEC2FLOAT',
    lambda value, curs: float(value) if value is not None else None,
)


def _register_dec2float() -> None:
    """Register the DEC2FLOAT typecast globally for the current process."""
    psycopg2.extensions.register_type(DEC2FLOAT)


# ============================================================
# PID-aware pool management
# ============================================================

_pools: dict[int, psycopg2.pool.ThreadedConnectionPool] = {}

# Largest number of pooled connections; also bounds the dead-connection retry.
_POOL_MAXCONN = 10


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL environment variable is not set. "
            "Copy .env.example to .env and configure."
        )
    return url


def get_pool() -> psycopg2.pool.ThreadedConnectionPool:
    """Return a ThreadedConnectionPool for the current PID, creating one if needed."""
    pid = os.getpid()
    pool = _pools.get(pid)
    if pool is None:
        _register_dec2float()
        pool = psycopg2.pool.ThreadedConnectionPool(
            minconn=1,
            maxconn=_POOL_MAXCONN,
            dsn=get_database_url(),
            # retail_velocity_decision_tool first: this repo's own schema holds
            # stg_category_benchmarks (U19a); the platform's marts follow.
            options=("-c search_path=retail_velocity_decision_tool,public_marts,public_staging,raw,public "
                     "-c statement_timeout=30000"),
            connect_timeout=5,
            # Give up on a silent dead peer in 5s, not minutes (Linux only).
            tcp_user_timeout=5000,
        )
        _pools[pid] = pool
    return pool


def _checkout(pool):
    """Return a pooled connection that answers SELECT 1.

    Fly suspends the machine when idle and the server drops its connections,
    so after a resume every pooled one can be dead. Dead ones are closed; once
    the idle ones are gone the pool opens a new one. If the database itself is
    down, getconn() raises and the caller handles it.
    """
    for attempt in range(_POOL_MAXCONN + 1):
        conn = pool.getconn()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            return conn
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            pool.putconn(conn, close=True)
            if attempt == _POOL_MAXCONN:
                raise
            logger.warning("Discarded a dead pooled connection")


@contextmanager
def get_conn():
    """Context manager that checks out a connection and returns it on exit.

    Usage::

        with get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT 1")
    """
    pool = get_pool()
    conn = _checkout(pool)
    try:
        yield conn
    finally:
        pool.putconn(conn)


