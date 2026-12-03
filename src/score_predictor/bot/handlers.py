import logging
import os
from datetime import date

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from dotenv import load_dotenv

from score_predictor.bot.channel import (
    daily_send,
    settle_yesterday_bets,
    weekly_send,
)
from score_predictor.workers.match_sync import sync_matches_for_date
from score_predictor.workers.predictor import update_prediction


load_dotenv()
ADMIN = os.getenv("ADMIN")

logger = logging.getLogger(__name__)
router = Router()


@router.message(Command("send_scores"))
async def send_scores(message: Message):
    if message.from_user.id == int(ADMIN):
        try:
            await daily_send()
            await message.answer("Успешно")
        except Exception as e:
            logger.error(f"Error in daily_send: {e}")
            await message.answer(f"Произошла ошибка при отправке результатов.\nОшибка: {e}")
    else:
        await message.answer("С новым годом, пошёл нафиг")


@router.message(Command("update_predictions"))
async def send_scores_update_prediction(message: Message):
    logger.info(f"Received update_prediction command from user {message.from_user.id}")
    if message.from_user.id == int(ADMIN):
        try:
            update_prediction()
            await message.answer("Успешно")
        except Exception as e:
            logger.error(f"Error in update_prediction: {e}")
            await message.answer(f"Произошла ошибка при обновлении предсказаний.\nОшибка: {e}")
    else:
        await message.answer("С новым годом, пошёл нафиг")


@router.message(Command("update_all"))
async def send_scores_update_all(message: Message):
    logger.info(f"Received update_all command from user {message.from_user.id}")
    if message.from_user.id == int(ADMIN):
        try:
            sync_matches_for_date(date.today())
            await settle_yesterday_bets()
            await message.answer("Успешно")
        except Exception as e:
            logger.error(f"Error in update_all: {e}")
            await message.answer(f"Произошла ошибка при update_all.\nОшибка: {e}")
    else:
        await message.answer("С новым годом, пошёл нафиг")


@router.message(Command("send_weekly"))
async def send_weekly_report(message: Message):
    logger.info(f"Received send_weekly command from user {message.from_user.id}")
    if message.from_user.id != int(ADMIN):
        await message.answer("С новым годом, пошёл нафиг")
        return
    try:
        await weekly_send()
        await message.answer("Успешно")
    except Exception as e:
        logger.error(f"Error in weekly_send: {e}")
        await message.answer(f"Произошла ошибка при отправке еженедельного отчёта.\nОшибка: {e}")
