import os
import time
import random
from typing import Callable, TypeVar
import psycopg
from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
#.
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://root@localhost:26260/todo_dist_db?sslmode=disable",
)

pool = ConnectionPool(
    conninfo=DATABASE_URL,
    min_size=4,
    max_size=20,
    kwargs={"row_factory": dict_row, "connect_timeout": 3},
)

T = TypeVar("T")


def run_in_transaction(fn: Callable[[psycopg.Connection], T], max_retries: int = 6) -> T:
    """
    Executes a database unit of work inside an explicit transaction with:
    1. Exponential backoff + jitter retry on CockroachDB SerializationFailure (SQLSTATE 40001).
    2. Automatic connection failover retry when a node goes down mid-flight.
    """
    for attempt in range(max_retries):
        try:
            with pool.connection() as conn:
                with conn.transaction():
                    return fn(conn)
        except errors.SerializationFailure:
            if attempt == max_retries - 1:
                raise
            backoff = (0.05 * (2 ** attempt)) + random.uniform(0, 0.05)
            time.sleep(backoff)
        except (psycopg.OperationalError, psycopg.InterfaceError):
            if attempt == max_retries - 1:
                raise
            time.sleep(0.15 * (attempt + 1))
    raise RuntimeError("Transaction failed after maximum retries")
