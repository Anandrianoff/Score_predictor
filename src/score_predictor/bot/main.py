"""Start the guarded match scheduler and production Telegram polling."""

import asyncio
import logging
from datetime import date
from zoneinfo import ZoneInfo

from score_predictor.isolation import guarded, select_profile


logger = logging.getLogger(__name__)


async def main():
    selected = select_profile("bot", service=True, modes=("test", "prod"))
    if selected.mode == "test" and selected.run_id is None:
        selected.fail("SCORE_RUN_ID", "TEST scheduling requires a temporary database")
    selected.check_database()
    selected.check_sstats()

    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from score_predictor.bot.channel import daily_send, make_bets_for_day, settle_yesterday_bets, weekly_send
    from score_predictor.data.connection import verify_database
    from score_predictor.workers.match_sync import sync_matches_for_date
    from score_predictor.workers.predictor import prepare_prediction, update_prediction

    prepared = prepare_prediction()
    delivery = None
    if selected.mode == "prod":
        from score_predictor.bot.create_bot import Delivery

        delivery = Delivery(poll=True, startup=True)

    verify_database()
    scheduler = AsyncIOScheduler(timezone=ZoneInfo("Europe/Moscow"))

    def sync_today():
        sync_matches_for_date(date.today())

    def predict_today():
        update_prediction(prepared=prepared)

    def sync_job(operation):
        def execute():
            try:
                operation()
            except Exception as error:
                logger.error("mode=%s operation=%s failed (%s)", selected.mode, operation.__name__, type(error).__name__)
        return execute

    def async_job(operation, **kwargs):
        async def execute():
            try:
                await operation(**kwargs)
            except Exception as error:
                logger.error("mode=%s operation=%s failed (%s)", selected.mode, operation.__name__, type(error).__name__)
        return execute

    try:
        if delivery is not None:
            await delivery.verify()
            await delivery.send_start_message()
        scheduler.add_job(sync_job(sync_today), "cron", hour=11, minute=22)
        scheduler.add_job(sync_job(predict_today), "cron", hour=11, minute=27)
        scheduler.add_job(async_job(make_bets_for_day), "cron", hour=11, minute=29)
        scheduler.add_job(async_job(settle_yesterday_bets), "cron", hour=11, minute=29)
        scheduler.add_job(async_job(daily_send, delivery=delivery), "cron", hour=11, minute=30, jitter=20)
        scheduler.add_job(async_job(weekly_send, delivery=delivery), "cron", day_of_week="tue", hour=11, minute=30)
        scheduler.start()
        if delivery is None:
            await asyncio.Event().wait()
        else:
            await delivery.start_polling()
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)
        if delivery is not None:
            await delivery.close()


@guarded
def run():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    # aiogram polling retries and logs raw transport errors internally.
    logging.getLogger("aiogram").setLevel(logging.CRITICAL + 1)
    asyncio.run(main())
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
