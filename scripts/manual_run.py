"""Run a single pipeline operation with an explicit environment."""

import argparse
import asyncio
import logging
from datetime import date, timedelta

from score_predictor.isolation import add_mode, cli_profile, guarded


@guarded
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["sync", "predict", "bets", "settle", "daily", "weekly", "full", "deposit"])
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--amount", type=float)
    parser.add_argument("--send", action="store_true", help="Request approved PROD delivery")
    add_mode(parser, temporary=True)
    args = parser.parse_args()
    command = args.command
    selected = cli_profile(args, command, modes=("test", "prod"))
    if command == "deposit":
        selected.fail("command", "bankroll deposits are disabled in V1")
    if args.date is None:
        selected.fail("--date", "date is required for this operation")
    if args.send and (selected.mode != "prod" or command not in {"daily", "weekly", "full"}):
        selected.fail("--send", "real delivery is only available to PROD report operations")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    selected.check_database()
    if command in {"sync", "full"}:
        selected.check_sstats()

    prepared = None
    if command in {"predict", "full"}:
        from score_predictor.workers.predictor import prepare_prediction

        prepared = prepare_prediction()

    delivery = None
    if args.send:
        from score_predictor.bot.create_bot import Delivery

        delivery = Delivery(poll=False, startup=False)

    from score_predictor.data.connection import verify_database

    verify_database()
    asyncio.run(run_steps(args, prepared, delivery))
    return 0


async def run_steps(args, prepared, delivery):
    from score_predictor.data.connection import operation_transaction

    try:
        if delivery is not None:
            await delivery.verify()
        with operation_transaction():
            if args.command in {"sync", "full"}:
                from score_predictor.workers.match_sync import sync_matches_for_date

                print(f"Matches synchronized: {sync_matches_for_date(args.date)}")
            if args.command in {"predict", "full"}:
                from score_predictor.workers.predictor import update_prediction

                update_prediction(args.date.isoformat(), prepared=prepared)
            if args.command in {"bets", "settle", "full"}:
                from score_predictor.workers.bets import FIXED_BET_AMOUNT, make_bets_for_date, settle_bets_for_date

                if args.command in {"bets", "full"}:
                    make_bets_for_date(args.date, FIXED_BET_AMOUNT)
                if args.command in {"settle", "full"}:
                    settle_bets_for_date(args.date - timedelta(days=1) if args.command == "full" else args.date)
            if args.command in {"daily", "weekly", "full"}:
                from score_predictor.bot.channel import daily_send, weekly_send

                report = weekly_send if args.command == "weekly" else daily_send
                await report(args.date, delivery=delivery)
    finally:
        if delivery is not None:
            await delivery.close()


if __name__ == "__main__":
    raise SystemExit(main())
