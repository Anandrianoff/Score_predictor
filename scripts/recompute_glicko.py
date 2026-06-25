"""Пересчитать локальные Glicko-2 рейтинги для всех матчей в БД.

# [GLICKO V2 EXPERIMENT] — этот скрипт целиком относится к эксперименту.
# Пишет в колонки matches.glicko_*_v2, оригинальные glicko_* от sstats не трогает.

Usage:
    py scripts/recompute_glicko.py [--test]

Идемпотентно: каждый запуск начинает с initial-значений и проходит все матчи
от старых к новым, записывая on-match snapshot в _v2 колонки.

Перед первым запуском проверь, что миграция применена (см. DataManager/sql_scripts.txt).
В прод — вручную через psql. В test — `init_test_db.py --migrate-glicko-v2`.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Recompute Glicko-2 v2 ratings for all matches.",
    )
    p.add_argument(
        "--test",
        action="store_true",
        help="Use test environment (.env.test, test DB).",
    )
    return p


def main() -> int:
    args = _build_parser().parse_args()

    if args.test:
        os.environ["SCORE_ENV"] = "test"

    # Импортируем после установки SCORE_ENV, чтобы engine привязался к нужной БД.
    from score_predictor.config import get_settings
    from score_predictor.data.manager import Session as SessionFactory
    from score_predictor.glicko import recompute_all_v2

    settings = get_settings()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    log = logging.getLogger("recompute_glicko")
    log.info(
        "Mode: %s | DB: %s",
        "TEST" if settings.is_test else "PROD",
        settings.db_name,
    )

    with SessionFactory() as session:
        processed = recompute_all_v2(session)

    log.info("Done. Processed %d matches.", processed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
