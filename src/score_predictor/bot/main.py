"""Bot entrypoint: APScheduler jobs + aiogram polling."""

from __future__ import annotations

import asyncio
import logging
from datetime import date
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from score_predictor.bot.channel import (
    daily_send,
    make_bets_for_day,
    send_start_message,
    settle_yesterday_bets,
    weekly_send,
)
from score_predictor.bot.create_bot import bot, dp
from score_predictor.bot.handlers import router
from score_predictor.workers.match_sync import sync_matches_for_date
from score_predictor.workers.predictor import update_prediction


# Все cron-задачи срабатывают по МСК независимо от системного TZ хоста.
scheduler = AsyncIOScheduler(timezone=ZoneInfo("Europe/Moscow"))


def _sync_today() -> None:
    sync_matches_for_date(date.today())


async def main():
    await send_start_message()
    scheduler.add_job(_sync_today, "cron", hour=11, minute=22)
    scheduler.add_job(update_prediction, "cron", hour=11, minute=27)
    scheduler.add_job(make_bets_for_day, "cron", hour=11, minute=29)
    scheduler.add_job(settle_yesterday_bets, "cron", hour=11, minute=29)
    scheduler.add_job(daily_send, "cron", hour=11, minute=30, jitter=20)
    scheduler.add_job(weekly_send, trigger="cron", day_of_week="tue", hour="11", minute="30")
    scheduler.start()

    dp.include_router(router)
    await dp.start_polling(bot)


def run() -> None:
    """Entry point for `score-bot` console script (see pyproject.toml)."""
    _log_fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    file_handler = RotatingFileHandler("ludobot.log", maxBytes=1_000_000, backupCount=6)

    logging.basicConfig(
        level=logging.INFO,
        handlers=[file_handler],
        format=_log_fmt,
    )
    logger = logging.getLogger(__name__)

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.critical("Бот не смог стартовать")


if __name__ == "__main__":
    run()
