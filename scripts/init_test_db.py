"""Create the test Postgres DB (if missing) and apply the ORM schema.

Usage:
    SCORE_ENV=test py scripts/init_test_db.py
    SCORE_ENV=test py scripts/init_test_db.py --recreate-bankroll-tables

Idempotent: safe to re-run. Refuses to run unless SCORE_ENV=test, to prevent
accidentally creating tables against the production database.

--recreate-bankroll-tables drops `transactions`, `bets` and the `transactiontype`
enum, then re-creates them via Base.metadata.create_all. Useful when the
bankroll schema evolves during development.

--migrate-glicko-v2 applies the [GLICKO V2 EXPERIMENT] migration (idempotent):
adds 6 nullable columns matches.glicko_*_v2 if missing. Mirrors the
"PENDING ON PROD" block in DataManager/sql_scripts.txt.
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url

from score_predictor.config import get_settings
from score_predictor.data.models import Base


def _admin_url(target_url: str) -> URL:
    """Return a URL that points at the cluster (database='postgres') with the same credentials."""
    return make_url(target_url).set(database="postgres")


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Initialize the test DB.")
    p.add_argument(
        "--recreate-bankroll-tables",
        action="store_true",
        help="Drop and re-create `transactions`, `bets`, and the `transactiontype` enum.",
    )
    # [GLICKO V2 EXPERIMENT] флаг — удалить вместе с экспериментом если откажемся.
    p.add_argument(
        "--migrate-glicko-v2",
        action="store_true",
        help="Apply Glicko v2 columns migration to `matches` (idempotent).",
    )
    return p


def main() -> int:
    args = _build_parser().parse_args()
    settings = get_settings()

    if not settings.is_test:
        print(
            "Refusing to run: SCORE_ENV is not 'test'. "
            "Set SCORE_ENV=test before running this script.",
            file=sys.stderr,
        )
        return 1

    target_db = settings.db_name
    admin_url = _admin_url(settings.sqlalchemy_url)

    print(f"Connecting to cluster as admin via {admin_url.render_as_string(hide_password=True)}")
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :n"),
            {"n": target_db},
        ).scalar()

        if exists:
            print(f"Database '{target_db}' already exists, skipping CREATE.")
        else:
            print(f"Creating database '{target_db}'...")
            conn.execute(text(f'CREATE DATABASE "{target_db}"'))
            print(f"Database '{target_db}' created.")

    engine = create_engine(settings.sqlalchemy_url)

    if args.recreate_bankroll_tables:
        print("Dropping transactions, bets, and transactiontype...")
        with engine.connect() as conn:
            conn.execute(text("DROP TABLE IF EXISTS transactions CASCADE"))
            conn.execute(text("DROP TABLE IF EXISTS bets CASCADE"))
            conn.execute(text("DROP TYPE IF EXISTS transactiontype"))
            conn.commit()
        print("Dropped.")

    print(f"Creating tables in '{target_db}' via Base.metadata.create_all...")
    Base.metadata.create_all(engine)
    print("Schema is up to date.")

    if args.migrate_glicko_v2:
        # [GLICKO V2 EXPERIMENT] — добавляет 6 колонок _v2 в matches.
        print("Applying Glicko v2 columns migration...")
        with engine.connect() as conn:
            for col in (
                "glicko_home_rating_v2",
                "glicko_home_rd_v2",
                "glicko_home_vol_v2",
                "glicko_away_rating_v2",
                "glicko_away_rd_v2",
                "glicko_away_vol_v2",
            ):
                conn.execute(text(f"ALTER TABLE matches ADD COLUMN IF NOT EXISTS {col} DOUBLE PRECISION"))
            conn.commit()
        print("Glicko v2 columns are in place.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
