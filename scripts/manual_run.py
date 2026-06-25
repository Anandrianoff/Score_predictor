"""Manual entrypoint for running individual pipeline steps.

Usage:
    py scripts/manual_run.py <command> [--date YYYY-MM-DD] [--amount N] [--test]

Commands:
    sync     — fetch matches for the date from sstats API into the DB
    predict  — run all models on matches in the DB for the date
    bets     — place Kelly-sized bets for the date using current bankroll
    settle   — update bet results and write settle transactions
    daily    — send the daily Telegram/VK report for the date
    weekly   — send the weekly Telegram/VK report ending on the date
    full     — sync → predict → bets → settle(yesterday) → daily, all for one date
    deposit  — add funds to the bankroll (requires --amount)

The --test flag switches DB and channels to the test environment (.env.test).
Without --test the script writes to production.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from datetime import date, datetime, timedelta


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run individual pipeline steps manually (debugging / sandbox).",
    )
    parser.add_argument(
        "command",
        choices=["sync", "predict", "bets", "settle", "daily", "weekly", "full", "deposit"],
        help="Which pipeline step to run.",
    )
    parser.add_argument(
        "--date",
        type=_parse_date,
        help="Target date in YYYY-MM-DD. Required for all commands except `deposit`.",
    )
    parser.add_argument(
        "--amount",
        type=float,
        help="Deposit amount (required for `deposit`).",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Use test environment (.env.test, test DB, VK disabled).",
    )
    return parser


def main() -> int:
    args = _build_parser().parse_args()

    if args.command != "deposit" and args.date is None:
        print(f"--date is required for command '{args.command}'", file=sys.stderr)
        return 2
    if args.command == "deposit" and args.amount is None:
        print("--amount is required for command 'deposit'", file=sys.stderr)
        return 2

    if args.test:
        os.environ["SCORE_ENV"] = "test"

    # Force config to load BEFORE importing modules that read env vars at module level
    # (e.g. data/manager.py builds its engine on import, bot/channel.py reads CHANNEL_ID).
    from score_predictor.config import get_settings

    settings = get_settings()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    log = logging.getLogger("manual_run")
    log.info(
        "Mode: %s | DB: %s | command: %s | date: %s",
        "TEST" if settings.is_test else "PROD",
        settings.db_name,
        args.command,
        args.date,
    )

    from score_predictor.bot.channel import (
        bet_size,
        daily_send,
        weekly_send,
    )
    from score_predictor.data import manager as DataManager
    from score_predictor.data.bankroll import BankrollManager
    from score_predictor.workers.bets import (
        make_bets_for_date,
        settle_bets_for_date,
    )
    from score_predictor.workers.match_sync import sync_matches_for_date
    from score_predictor.workers.predictor import update_prediction

    if args.command == "deposit":
        with DataManager.Session() as session:
            bm = BankrollManager(session)
            bm.deposit(args.amount)
            session.commit()
            log.info("Balance after deposit: %.2f", bm.get_balance())
        log.info("Done.")
        return 0

    date_str = args.date.strftime("%Y-%m-%d")
    yesterday = args.date - timedelta(days=1)

    if args.command == "sync":
        sync_matches_for_date(args.date)
    elif args.command == "predict":
        update_prediction(date_str)
    elif args.command == "bets":
        make_bets_for_date(args.date, bet_size)
    elif args.command == "settle":
        settle_bets_for_date(args.date)
    elif args.command == "daily":
        asyncio.run(daily_send(args.date))
    elif args.command == "weekly":
        asyncio.run(weekly_send(args.date))
    elif args.command == "full":
        log.info("Step 1/5: sync matches")
        sync_matches_for_date(args.date)
        log.info("Step 2/5: predictions")
        update_prediction(date_str)
        log.info("Step 3/5: place bets")
        make_bets_for_date(args.date, bet_size)
        log.info("Step 4/5: settle yesterday (%s)", yesterday)
        settle_bets_for_date(yesterday)
        log.info("Step 5/5: daily report")
        asyncio.run(daily_send(args.date))

    log.info("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
