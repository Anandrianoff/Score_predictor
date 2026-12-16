"""Recompute experimental Glicko-2 fields on an approved temporary TEST database."""

import argparse

from score_predictor.isolation import add_mode, cli_profile, guarded


@guarded
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_mode(parser, temporary=True)
    args = parser.parse_args()
    cli_profile(args, "recompute", modes=("test",), temporary=True).check_database()

    from score_predictor.data.connection import session, verify_database
    from score_predictor.glicko import recompute_all_v2

    verify_database()
    with session() as connection:
        processed = recompute_all_v2(connection)
    print(f"Processed matches: {processed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
