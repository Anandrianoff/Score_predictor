"""Verified production delivery clients, created only for enabled operations."""

import asyncio
import logging
import random

import requests
from aiogram import Bot, Dispatcher

from score_predictor.isolation import profile


logger = logging.getLogger(__name__)


class Delivery:
    def __init__(self, *, poll, startup):
        selected = profile()
        if selected.mode != "prod":
            selected.fail("delivery", "real delivery is disabled for this mode")
        channels = selected.rules.get("CHANNELS")
        if not isinstance(channels, list) or any(channel not in ("telegram", "vk") for channel in channels):
            selected.fail("CHANNELS", "enabled channels are missing or invalid")
        self.channels = tuple(channels)
        self.poll = poll
        startup_enabled = selected.rules.get("VK_STARTUP", False)
        if not isinstance(startup_enabled, bool):
            selected.fail("VK_STARTUP", "expected a boolean")
        self.startup = startup and startup_enabled
        self.token = selected.require("TOKEN") if poll or "telegram" in channels else None
        self.bot = None
        self.verified = False
        self.chat = self._integer("CHANNEL_ID") if "telegram" in channels else None
        self.telegram_id = self._integer("TELEGRAM_BOT_ID", from_policy=True) if self.token else None
        self.vk_token = selected.require("TOKEN_VK") if self.startup or "vk" in channels else None
        self.group = self._integer("VK_GROUP_ID") if self.vk_token else None
        self.vk_account = self._integer("VK_ACCOUNT_ID", from_policy=True) if self.vk_token else None
        self.admin = self._integer("VK_ADMIN_ID") if self.startup else None
        if self.group is not None and abs(self.group) != self.vk_account:
            selected.fail("VK_GROUP_ID", "approved recipient does not belong to the approved account")

    def _integer(self, name, *, from_policy=False):
        selected = profile()
        value = selected.expected(name) if from_policy else selected.match(name)
        try:
            number = int(value)
        except ValueError:
            selected.fail(name, "expected a numeric resource identifier")
        if number == 0:
            selected.fail(name, "expected a nonzero resource identifier")
        return number

    def _vk(self, method, params):
        response = requests.post(
            f"https://api.vk.com/method/{method}", timeout=20, allow_redirects=False,
            data={**params, "access_token": self.vk_token, "v": "5.199"},
        )
        if response.status_code != 200:
            profile().fail("TOKEN_VK", "VK rejected the request")
        result = response.json()
        if "response" not in result:
            profile().fail("TOKEN_VK", "VK rejected the request")
        return result["response"]

    async def verify(self):
        selected = profile()
        if self.token:
            try:
                self.bot = Bot(token=self.token)
                account = await self.bot.get_me()
                if not account.is_bot or account.id != self.telegram_id:
                    selected.fail("TELEGRAM_BOT_ID", "Telegram account does not match policy")
            except Exception:
                selected.fail("TELEGRAM_BOT_ID", "cannot confirm Telegram bot identity")
        if self.vk_token:
            try:
                # With a community token and no group IDs, VK returns its community.
                response = await asyncio.to_thread(self._vk, "groups.getById", {})
                groups = response.get("groups", []) if isinstance(response, dict) else response
                if len(groups) != 1 or groups[0]["id"] != self.vk_account:
                    selected.fail("VK_ACCOUNT_ID", "VK community does not match policy")
            except Exception:
                selected.fail("VK_ACCOUNT_ID", "cannot confirm VK community identity")
        self.verified = True

    def _assert_verified(self):
        if not self.verified:
            profile().fail("delivery", "delivery identities have not been verified")

    async def send(self, message):
        self._assert_verified()
        if "telegram" in self.channels:
            try:
                await self.bot.send_message(self.chat, message)
            except Exception:
                logger.error("Telegram did not deliver the report")
        if "vk" in self.channels:
            try:
                await asyncio.to_thread(self._vk, "wall.post", {
                    "owner_id": -abs(self.group), "message": message, "from_group": 1,
                })
            except Exception:
                logger.error("VK did not deliver the report")

    async def send_start_message(self):
        self._assert_verified()
        if self.startup:
            try:
                await asyncio.to_thread(self._vk, "messages.send", {
                    "user_id": self.admin, "random_id": random.randint(1, 2_147_483_647),
                    "message": "Score Predictor is running",
                })
            except Exception:
                logger.error("VK did not deliver the startup message")

    async def start_polling(self):
        self._assert_verified()
        await Dispatcher().start_polling(self.bot, close_bot_session=False)

    async def close(self):
        if self.bot is not None:
            await self.bot.session.close()
