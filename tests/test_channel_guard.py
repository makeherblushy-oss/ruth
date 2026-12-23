"""Regression: configured Unsent channels must not be auto-left."""
from dataclasses import replace
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,patch
import unittest
import test_ruthless
import main
from telegram.ext import ApplicationHandlerStop

class ChannelGuardTest(unittest.IsolatedAsyncioTestCase):
    async def run_guard(self,chat, *, allowed_alias=False):
        config=replace(main.settings,main_channel_id="@maincircle",menfess_channel_id="-1009876543210")
        bot=S(leave_chat=AsyncMock(),get_chat=AsyncMock(return_value=S(type="channel",id=chat.id if allowed_alias else -1001234567890)))
        ctx=S(bot=bot)
        with patch.object(main,"settings",config):
            try:await main.enforce_allowed_groups(S(effective_chat=chat),ctx)
            except ApplicationHandlerStop:stopped=True
            else:stopped=False
        return bot,stopped

    async def test_two_channels_configured(self):
        for chat in (S(type="channel",id=-1009876543210,username=None),S(type="channel",id=-1001234567890,username="MainCircle")):
            bot,stop=await self.run_guard(chat)
            bot.leave_chat.assert_not_awaited();self.assertTrue(stop)

    async def test_alias_resolves_same_channel(self):
        bot,stop=await self.run_guard(S(type="channel",id=-1003333333333,username=None),allowed_alias=True)
        bot.leave_chat.assert_not_awaited();self.assertTrue(stop)

    async def test_foreign_channel_and_group_still_left(self):
        for chat in (S(type="channel",id=-1003333333333,username="unknown"),S(type="supergroup",id=-1009876543210,username="maincircle")):
            bot,stop=await self.run_guard(chat)
            bot.leave_chat.assert_awaited_once_with(chat.id);self.assertTrue(stop)

    async def test_current_main_group_unchanged(self):
        bot,stop=await self.run_guard(S(type="supergroup",id=main.settings.main_group_id))
        bot.leave_chat.assert_not_awaited();self.assertFalse(stop)
