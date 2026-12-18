"""Verified PostgreSQL connections and the shared TEST transaction boundary."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache

from sqlalchemy import URL, create_engine, event, text
from sqlalchemy.orm import Session as OrmSession

from score_predictor.isolation import IsolationError, profile


_draft_connection = ContextVar("score_draft_connection", default=None)
DATASET_LOCK = 9002


def readonly():
    selected = profile()
    return selected.mode == "dev" or selected.operation == "train"


@lru_cache(maxsize=1)
def engine():
    selected = profile()
    selected.check_database()
    url = URL.create(
        "postgresql+psycopg2",
        host=selected.require("DB_HOST"),
        port=int(selected.require("DB_PORT")),
        database=selected.require("DB_NAME"),
        username=selected.require("DB_USER"),
        password=selected.require("DB_PASSWORD"),
    )
    args = {"connect_timeout": 5, "options": "-c search_path=public,pg_catalog"}
    if readonly():
        args["options"] += " -c default_transaction_read_only=on"
    if selected.mode in {"dev", "test"} and url.host == "localhost":
        args["hostaddr"] = "127.0.0.1"
    db = create_engine(
        url, connect_args=args, hide_parameters=True, pool_pre_ping=True,
        isolation_level="REPEATABLE READ" if readonly() else "READ COMMITTED",
    )

    @event.listens_for(db, "connect")
    def verify_connection(connection, _record):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_catalog.current_database(), current_user")
                if cursor.fetchone() != (url.database, url.username):
                    selected.fail("DB_NAME/DB_USER", "connected database or role does not match policy")
                cursor.execute("SELECT cluster_id, run_id FROM score_guard.identity")
                if cursor.fetchall() != [(selected.expected("DB_CLUSTER"), selected.run_id)]:
                    selected.fail("DB_CLUSTER", "connected cluster or run identity does not match policy")
        except Exception as error:
            if isinstance(error, IsolationError):
                raise
            selected.fail("DB_CLUSTER", "cannot verify connected database identity")
        finally:
            connection.rollback()

    return db


def verify_database():
    try:
        with engine().connect():
            pass
    except Exception as error:
        if isinstance(error, IsolationError):
            raise
        profile().fail("DB_HOST", "could not open a verified PostgreSQL connection")


def session(*args, **kwargs):
    connection = _draft_connection.get()
    if connection is not None:
        return OrmSession(connection, *args, join_transaction_mode="create_savepoint", **kwargs)
    if profile().mode == "test" and profile().run_id is None and not readonly():
        profile().fail("DB_NAME", "main TEST sessions require an explicit transaction boundary")
    return OrmSession(engine(), *args, **kwargs)


def _lock_dataset(connection, *, shared=False):
    statement = (
        "SELECT pg_try_advisory_xact_lock_shared(:key)" if shared
        else "SELECT pg_try_advisory_xact_lock(:key)"
    )
    if not connection.execute(text(statement), {"key": DATASET_LOCK}).scalar_one():
        profile().fail("dataset", "another operation holds the dataset lock")


def _dataset_version(connection):
    rows = connection.execute(text("SELECT state, version FROM score_guard.dataset")).all()
    if len(rows) != 1 or rows[0][0] != "clean" or not rows[0][1]:
        profile().fail("dataset", "clean dataset version is not confirmed")
    return rows[0][1]


@contextmanager
def operation_transaction(*, accept_version=None):
    selected = profile()
    draft = selected.mode == "test" and selected.run_id is None
    if not draft and accept_version is None:
        yield
        return
    with engine().connect() as connection, connection.begin() as transaction:
        if draft:
            _lock_dataset(connection)
            _dataset_version(connection)
        token = _draft_connection.set(connection)
        try:
            yield
            if accept_version is None:
                transaction.rollback()
            elif draft:
                connection.execute(
                    text("UPDATE score_guard.dataset SET version = :version"),
                    {"version": accept_version},
                )
        finally:
            _draft_connection.reset(token)


@contextmanager
def training_snapshot():
    with engine().begin() as connection:
        _lock_dataset(connection, shared=True)
        yield connection, _dataset_version(connection)
