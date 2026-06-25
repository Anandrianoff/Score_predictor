"""Backfill historical match data into the DB for model training.

Walks a date range day-by-day and calls `sync_matches_for_date(day)` for each.
That function is idempotent: it upserts by `match_api_id`, so re-running the
backfill over the same window is safe and simply refreshes existing rows
(scores, closing odds, glicko ratings).

For each match the following fields end up in the DB — enough to train
glicko_rf_v3 / glicko_rf_v2 (see `ml/experiments/`):
  - start_match, season, home_team, away_team
  - home_goals, away_goals, winner
  - psch, pscd, psca       (closing odds — pulled from /Games/list)
  - glicko_home_rating / rd / vol
  - glicko_away_rating / rd / vol

USAGE
-----
1) Get target DB right.
   For test sandbox:
       $env:SCORE_ENV = "test"        (PowerShell)
       export SCORE_ENV=test          (bash)
   Or pass `--test` to the script — it does the same.
   Without --test the script writes to the production DB.

2) Run with a date range:
       py scripts/backfill_history.py --from 2024-08-01 --to 2024-12-31
       py scripts/backfill_history.py --from 2026-05-15 --to 2026-05-18 --test
       py scripts/backfill_history.py --from 2024-08-01 --to 2025-06-01 --sleep 0.5

Arguments:
   --from YYYY-MM-DD   first day to include (required)
   --to   YYYY-MM-DD   last  day to include — inclusive (required)
   --sleep SECONDS     pause between days to avoid API rate-limit. Default 1.5.
                       sstats accepts ~1 req/sec without throttling.
   --test              use .env.test and the test DB.

The script prints a one-line summary per day and a final total.
Safe to interrupt (Ctrl-C) — already-committed days stay in the DB.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Backfill historical matches for model training.")
    p.add_argument("--from", dest="date_from", required=True, type=_parse_date,
                   help="First day (inclusive), YYYY-MM-DD.")
    p.add_argument("--to", dest="date_to", required=True, type=_parse_date,
                   help="Last day (inclusive), YYYY-MM-DD.")
    p.add_argument("--sleep", type=float, default=1.5,
                   help="Seconds to sleep between days. Default 1.5.")
    p.add_argument("--test", action="store_true",
                   help="Use test environment (.env.test, test DB).")
    return p


def main() -> int:
    args = _build_parser().parse_args()

    if args.date_from > args.date_to:
        print("--from must be <= --to", file=sys.stderr)
        return 2

    if args.test:
        os.environ["SCORE_ENV"] = "test"

    # Import AFTER setting SCORE_ENV so the engine binds to the right DB.
    from score_predictor.config import get_settings
    from score_predictor.workers.match_sync import sync_matches_for_date

    settings = get_settings()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    log = logging.getLogger("backfill")
    log.info(
        "Mode: %s | DB: %s | range: %s .. %s | sleep: %.2fs",
        "TEST" if settings.is_test else "PROD",
        settings.db_name,
        args.date_from,
        args.date_to,
        args.sleep,
    )

    total_days = (args.date_to - args.date_from).days + 1
    total_matches = 0
    failed_days: list[date] = []

    day = args.date_from
    for i in range(total_days):
        try:
            count = sync_matches_for_date(day)
            total_matches += count
            log.info("[%d/%d] %s — %d matches", i + 1, total_days, day, count)
        except Exception as e:
            failed_days.append(day)
            log.exception("[%d/%d] %s — FAILED: %s", i + 1, total_days, day, e)

        day += timedelta(days=1)
        if i < total_days - 1 and args.sleep > 0:
            time.sleep(args.sleep)

    log.info(
        "Backfill done. %d/%d days processed, %d matches total, %d failed days.",
        total_days - len(failed_days), total_days, total_matches, len(failed_days),
    )
    if failed_days:
        log.warning("Failed days: %s", ", ".join(str(d) for d in failed_days))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
