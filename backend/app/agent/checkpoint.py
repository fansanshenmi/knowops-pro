"""Explicit, pinned checkpoint DDL; runtime never creates or upgrades tables."""

import hashlib
from contextlib import contextmanager
from importlib.metadata import version

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from psycopg.rows import dict_row

MIGRATIONS_HASH = "b61d83ce19b67141d851d7fa29a73ecc6f5cd8e9d45c1aa0f6b6f9ebe50f26bf"


def verify_library():
    if (
        version("langgraph-checkpoint-postgres") != "3.2.0"
        or hashlib.sha256("\n".join(PostgresSaver.MIGRATIONS).encode()).hexdigest()
        != MIGRATIONS_HASH
    ):
        raise RuntimeError("CHECKPOINT_LIBRARY_NOT_APPROVED")


@contextmanager
def checkpoint_connection(settings):
    verify_library()
    url = settings.sqlalchemy_url
    with psycopg.connect(
        host=url.host,
        port=url.port or 5432,
        user=url.username,
        password=url.password,
        dbname=url.database,
        autocommit=True,
        row_factory=dict_row,
        connect_timeout=5,
        options="-c statement_timeout=15000",
    ) as connection:
        connection.execute(
            sql.SQL("SET search_path TO {}").format(
                sql.Identifier(settings.agent_checkpoint_schema)
            )
        )
        yield connection


def initialize(settings):
    """Run only via reviewed CLI or explicit isolated-test fixture."""
    with checkpoint_connection(settings) as conn:
        conn.execute("SELECT pg_advisory_lock(583902151)")
        try:
            conn.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(
                    sql.Identifier(settings.agent_checkpoint_schema)
                )
            )
            exists = conn.execute("SELECT to_regclass('checkpoint_migrations') AS t").fetchone()
            if exists["t"] is not None:
                current = conn.execute("SELECT max(v) AS v FROM checkpoint_migrations").fetchone()[
                    "v"
                ]
                if current is not None and current >= len(PostgresSaver.MIGRATIONS):
                    raise RuntimeError("CHECKPOINT_VERSION_NEWER_THAN_APPLICATION")
            PostgresSaver(conn).setup()
        finally:
            conn.execute("SELECT pg_advisory_unlock(583902151)")


def saver(conn):
    current = conn.execute("SELECT max(v) AS v FROM checkpoint_migrations").fetchone()["v"]
    if current != len(PostgresSaver.MIGRATIONS) - 1:
        raise RuntimeError("CHECKPOINT_INITIALIZATION_REQUIRED")
    return PostgresSaver(conn)
