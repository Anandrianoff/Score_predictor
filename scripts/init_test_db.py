"""Apply the ORM schema to a separately provisioned temporary TEST database."""

import argparse

from score_predictor.isolation import add_mode, cli_profile, guarded


@guarded
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_mode(parser, temporary=True)
    parser.add_argument("--recreate-bankroll-tables", action="store_true")
    parser.add_argument("--migrate-glicko-v2", action="store_true")
    args = parser.parse_args()
    cli_profile(args, "init", modes=("test",), temporary=True).check_database()

    from sqlalchemy import text

    from score_predictor.data.connection import engine, verify_database
    from score_predictor.data.models import Base

    verify_database()
    with engine().begin() as connection:
        if args.recreate_bankroll_tables:
            connection.execute(text("DROP TABLE IF EXISTS public.transactions"))
            connection.execute(text("DROP TABLE IF EXISTS public.bets"))
            connection.execute(text("DROP TYPE IF EXISTS public.transactiontype"))
        Base.metadata.create_all(connection)
        if args.migrate_glicko_v2:
            for column in (
                "glicko_home_rating_v2", "glicko_home_rd_v2", "glicko_home_vol_v2",
                "glicko_away_rating_v2", "glicko_away_rd_v2", "glicko_away_vol_v2",
            ):
                connection.execute(text(f"ALTER TABLE public.matches ADD COLUMN IF NOT EXISTS {column} DOUBLE PRECISION"))
    print("Approved TEST run schema is up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
