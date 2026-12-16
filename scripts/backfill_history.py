"""Check and optionally accept a complete historical match range atomically."""

import argparse
import logging
import time
from datetime import date, timedelta
from uuid import uuid4

from score_predictor.isolation import add_mode, cli_profile, guarded


@guarded
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_mode(parser)
    parser.add_argument("--from", dest="first", required=True, type=date.fromisoformat)
    parser.add_argument("--to", dest="last", required=True, type=date.fromisoformat)
    parser.add_argument("--sleep", type=float, default=1.5)
    parser.add_argument("--accept-history", action="store_true", help="Persist a verified package on main TEST")
    args = parser.parse_args()
    selected = cli_profile(args, "backfill", modes=("test", "prod"))
    if args.first > args.last or args.sleep < 0:
        selected.fail("range", "expected an ascending date range and a nonnegative delay")
    if args.accept_history and selected.mode != "test":
        selected.fail("--accept-history", "this confirmation is for the main TEST history")
    if args.last >= date.today():
        selected.fail("--to", "historical backfill requires a completed date range")
    selected.check_database()
    selected.check_sstats()

    from score_predictor.data.connection import operation_transaction, verify_database
    from score_predictor.workers.match_sync import sync_matches_for_date

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    verify_database()
    version = uuid4().hex if args.accept_history or selected.mode == "prod" else None
    covered = 0
    history_ids: set[int] = set()
    with operation_transaction(accept_version=version):
        for offset in range((args.last - args.first).days + 1):
            day = args.first + timedelta(days=offset)
            if offset and args.sleep:
                time.sleep(args.sleep)
            count = sync_matches_for_date(day, history_ids=history_ids)
            print(f"{day} league=235 matches={count}")
            covered += count
        if not covered:
            selected.fail("dataset", "no matches in the requested history")
    print(f"mode={selected.mode} league=235 rows={covered} dataset={version or 'draft-rolled-back'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
