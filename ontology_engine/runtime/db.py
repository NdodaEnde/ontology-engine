"""The connection pool.

Before this, every request opened a fresh libpq connection — and an
*authenticated* request opened two, because resolving the caller's roles ran on
its own connection before the handler opened another. At a few requests per
second on a laptop that is invisible; against a hospital's Postgres, where a
connection costs a backend process and a TCP+TLS handshake, it is the first
thing to fall over.

TENANCY: one pool per process, because tenancy is database-per-client and a
deployment serves one tenant. If a process ever fronts several tenants this
becomes a pool *per DATABASE_URL* — never a shared pool with a switched
`search_path`, which would put two clients' data one bug away from each other.

SIZING: max_size defaults deliberately low. Postgres' own max_connections is the
scarce resource, and N replicas × max_size must stay under it with headroom for
migrations and a human with psql. Raising this without raising the server's
limit converts a slow endpoint into a site-wide outage.
"""

import os
import threading

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DB_URL = os.environ.get(
    "DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:54322/postgres"
)

POOL_MIN = int(os.environ.get("OE_POOL_MIN", "1"))
POOL_MAX = int(os.environ.get("OE_POOL_MAX", "10"))
# How long a request waits for a free connection before giving up. Bounded on
# purpose: a request queueing forever holds a worker and turns pool exhaustion
# into a hang rather than a fast, visible 503.
POOL_TIMEOUT = float(os.environ.get("OE_POOL_TIMEOUT", "5"))

_pool = ConnectionPool(
    DB_URL,
    min_size=POOL_MIN,
    max_size=POOL_MAX,
    timeout=POOL_TIMEOUT,
    max_lifetime=int(os.environ.get("OE_POOL_MAX_LIFETIME", "1800")),
    kwargs={"autocommit": True, "row_factory": dict_row},
    # Do not connect at import time: the module must be importable with the
    # database down (tests collect, --help runs, a container starts before its
    # sidecar). open() happens in the app's lifespan.
    open=False,
    name="ontology-engine",
)


_state_lock = threading.Lock()
_opened = False
_closed = False


def open_pool() -> None:
    """Idempotent. Called from the app's lifespan, and lazily on first use."""
    global _opened
    with _state_lock:
        if _closed:
            raise RuntimeError("connection pool was closed and cannot be reopened")
        if not _opened:
            _pool.open()
            _opened = True


def close_pool() -> None:
    global _opened, _closed
    with _state_lock:
        if _opened and not _closed:
            _pool.close()
            _closed = True
            _opened = False


def connection():
    """Borrow a connection. Use as a context manager; it returns to the pool on
    exit, including when the body raises.

    Opens the pool on first use rather than assuming startup has run. Two real
    cases need this: a request that arrives while the app is still starting, and
    a test client constructed without entering the lifespan context — neither
    should fail with "the pool is not open yet", which describes our own
    lifecycle rather than anything the caller did wrong.
    """
    if not _opened:
        open_pool()
    return _pool.connection()


def stats() -> dict:
    """Pool telemetry for /health/detail — the numbers you actually want when
    the API is slow and you need to know whether it is waiting on the database."""
    s = _pool.get_stats()
    return {
        "size": s.get("pool_size"),
        "available": s.get("pool_available"),
        "waiting": s.get("requests_waiting"),
        "max": POOL_MAX,
        # A non-zero errors count is the signal that the database is refusing or
        # dropping connections, which looks identical to "the app is slow" from
        # the outside.
        "connection_errors": s.get("connections_errors", 0),
    }
