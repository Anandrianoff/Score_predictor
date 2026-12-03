"""Channel/VK posting + daily/weekly report formatting."""

from __future__ import annotations

import asyncio
import logging
import os
import random
from datetime import date, datetime, timedelta

import requests
from dotenv import load_dotenv

from score_predictor.bot.create_bot import bot
from score_predictor.config import get_settings
from score_predictor.data import models as DataModels
from score_predictor.data.api_models import BetResultsDTO
from score_predictor.data.manager import get_bet_results_by_date, get_matches_by_date
from score_predictor.workers.bets import FIXED_BET_AMOUNT, make_bets_for_date, settle_bets_for_date


logger = logging.getLogger(__name__)

load_dotenv()
CHANNEL_ID = os.getenv("CHANNEL_ID")
VK_TOKEN = os.getenv("TOKEN_VK")
GROUP_ID = os.getenv("VK_GROUP_ID")
bet_size = FIXED_BET_AMOUNT
VK_ADMIN_ID = os.getenv("VK_ADMIN_ID")


def _as_date(d):
    """Accept str 'YYYY-MM-DD', datetime.date, or datetime.datetime."""
    if d is None:
        return date.today()
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    if isinstance(d, str):
        return datetime.strptime(d, "%Y-%m-%d").date()
    return date.today()


def _format_result(home_team_name, away_team_name, result):
    if result is None:
        return "None"
    if result == DataModels.MatchResult.home:
        return home_team_name
    if result == DataModels.MatchResult.draw:
        return "ничья"
    return away_team_name


async def send_start_message():
    if get_settings().is_test:
        logger.info("Skipping VK start message (test mode)")
        return None
    logger.info("Sending start message to VK")
    url = "https://api.vk.com/method/messages.send"
    message = "Стартую бота для вк"
    params = {
        "user_id": VK_ADMIN_ID,
        "random_id": random.randint(1, 2_147_483_647),
        "message": message,
        "access_token": VK_TOKEN,
        "v": "5.199",
    }
    response = requests.get(url, params=params, timeout=20)
    logger.info(f"VK API response for start message: {response.status_code} {response.text}")
    return response.json()


async def send_message_to_vk(message: str):
    if get_settings().is_test:
        logger.info("Skipping VK message (test mode)")
        return
    url = "https://api.vk.com/method/wall.post"
    params = {
        "owner_id": GROUP_ID,
        "message": message,
        "from_group": 1,
        "access_token": VK_TOKEN,
        "v": "5.199",
    }
    logger.info(f"Sending message to VK, to URL: {url}")
    response = requests.get(url, params=params)
    logger.info(f"VK API response: {response.status_code} {response.text}")


async def make_bets_for_day(bets_date=None) -> None:
    bets_date = bets_date or date.today()
    await asyncio.to_thread(make_bets_for_date, bets_date, bet_size)


async def settle_yesterday_bets(day_to_update=None) -> None:
    yesterday = day_to_update or date.today() - timedelta(days=1)
    await asyncio.to_thread(settle_bets_for_date, yesterday)


async def form_daily_message(send_date=None) -> str:
    d = _as_date(send_date)
    yesterday = d - timedelta(days=1)
    today_matches = await get_matches(d)
    yesterday_matches = await get_matches(yesterday)

    message = ""
    if len(today_matches) > 0:
        message = "📅 Список матчей на сегодня:\n"

        matches_count = 1
        for m in today_matches:
            if m.start_match is None:
                continue
            message += f"{matches_count}. {m.home_team_name_rus} — {m.away_team_name_rus} ({m.start_match:%H:%M})\n"
            if m.winner_predict is not None:
                message += (
                    f"Прогноз: {_format_result(m.home_team_name_rus, m.away_team_name_rus, m.winner_predict)}\n"
                )
            else:
                message += "Прогноз недоступен\n"
            if m.bet_amount is not None and m.bet_odds is not None:
                message += f"Виртуальная ставка: {m.bet_amount:g} с коэффициентом {m.bet_odds:.2f}\n\n"
            else:
                message += "Ставка пропущена\n\n"
            matches_count += 1

    if len(yesterday_matches) > 0:
        message += "🔙 Итоги вчерашних матчей:\n"

        matches_count = 1
        total_profit = 0
        total_spent = 0
        for m in yesterday_matches:
            if m.start_match is None:
                continue
            message += f"{matches_count}. {m.home_team_name_rus} — {m.away_team_name_rus}\n"
            if m.home_goals is not None and m.away_goals is not None:
                message += f"Счёт: {m.home_goals}:{m.away_goals}\n"
            if m.bet_amount is None:
                message += "Ставка пропущена\n\n"
            elif m.bet_profit is None:
                message += "Ставка ещё не рассчитана\n\n"
            else:
                total_profit += m.bet_profit
                total_spent += m.bet_amount
                message += f"Результат виртуальной ставки: {m.bet_profit:+g}\n\n"
            matches_count += 1
        if total_spent == 0:
            message += "ИТОГ ДНЯ: ROI не рассчитан, оборот 0"
        elif total_profit >= 0:
            message += f"✅ ИТОГ ДНЯ: прибыль {total_profit} (ROI {total_profit / total_spent:.2%})"
        else:
            message += f"❌ ИТОГ ДНЯ: убыток {-total_profit} (ROI {total_profit / total_spent:.2%})"

    return message


async def daily_send(send_date=None) -> None:
    # Side-effects (make bets / update yesterday) are scheduled in `score_predictor.bot.main`.
    message = await form_daily_message(send_date=send_date or date.today())
    message = message.strip()
    if message:
        try:
            logger.info(f"Sending daily message to Telegram: {message}")
            await bot.send_message(CHANNEL_ID, message)
        except Exception as e:
            logger.error(f"Failed to send message to Telegram: {e}")
        try:
            await send_message_to_vk(message)
        except Exception as e:
            logger.error(f"Failed to send message to VK: {e}")


async def get_matches(match_date):
    matches_result = get_matches_by_date(match_date)
    return matches_result.matches


async def weekly_send(week_date=None):
    today = week_date or date.today()
    start = _as_date(today) - timedelta(days=7)
    bets = get_bet_results_by_date(start, today)
    message = await build_weekly_stats(bets)
    if message:
        try:
            logger.info(f"Sending weekly message to Telegram: {message}")
            await bot.send_message(CHANNEL_ID, message)
        except Exception as e:
            logger.error(f"Failed to send message to Telegram: {e}")
        try:
            await send_message_to_vk(message)
        except Exception as e:
            logger.error(f"Failed to send message to VK: {e}")


async def build_weekly_stats(bets_result: BetResultsDTO | None):
    if bets_result is None or bets_result.matches_count == 0:
        return None
    message = "📊 Статистика ставок за прошедшую неделю:\n"
    message += f"Всего ставок: {bets_result.matches_count}\n"
    message += f"Угадано: {bets_result.guess_matches}\n"
    message += f"Не угадано: {bets_result.not_guess_matches}\n"
    message += f"Потрачено: {bets_result.bet_amount}\n"
    if bets_result.bet_amount == 0:
        message += "ROI не рассчитан, оборот 0"
    elif bets_result.bet_profit >= 0:
        message += (
            f"Прибыль: {bets_result.bet_profit} "
            f"(ROI {bets_result.bet_profit / bets_result.bet_amount:.2%})"
        )
    else:
        message += (
            f"Убыток: {-bets_result.bet_profit} "
            f"(ROI {bets_result.bet_profit / bets_result.bet_amount:.2%})"
        )
    return message
