"""Offline regression: native restrict permissions follow intended Ruthless policy."""
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock
# Load test environment fixture before importing application.
from test_ruthless import Conn
from bot.utils.group_sync import sync_telegram_group_admin, rights_for_role
from bot.config import settings


class GroupSyncPermissionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_staff_do_not_receive_native_restrict_rights(self):
        for role in ("Co-Founder", "Head Administrator", "Administrator", "Moderator"):
            with self.subTest(role=role):
                bot=S(get_me=AsyncMock(return_value=S(id=99)),
                      get_chat_member=AsyncMock(side_effect=[
                          S(status="member"),
                          S(status="administrator",can_promote_members=True),
                          S(status="administrator",custom_title=role[:16],**rights_for_role(role))
                      ]),
                      promote_chat_member=AsyncMock(),
                      set_chat_administrator_custom_title=AsyncMock())
                ok,_=await sync_telegram_group_admin(S(bot=bot),22,role)
                self.assertTrue(ok)
                self.assertFalse(bot.promote_chat_member.await_args.kwargs["can_restrict_members"])
                self.assertFalse(bot.promote_chat_member.await_args.kwargs["can_promote_members"])
                self.assertTrue(bot.promote_chat_member.await_args.kwargs["can_delete_messages"])

    async def test_operator_role_sync_does_not_change_native_rights(self):
        bot=S(promote_chat_member=AsyncMock(),
              get_chat_member=AsyncMock(return_value=S(status="administrator",can_restrict_members=True)))
        ok,_=await sync_telegram_group_admin(S(bot=bot),settings.owner_id,"Co-Founder")
        self.assertTrue(ok)
        bot.promote_chat_member.assert_not_awaited()

    async def test_actual_founder_is_not_promoted_or_demoted(self):
        bot=S(get_chat_member=AsyncMock(return_value=S(status="creator")),promote_chat_member=AsyncMock())
        ok,_=await sync_telegram_group_admin(S(bot=bot),88,"Founder")
        self.assertTrue(ok)
        bot.promote_chat_member.assert_not_awaited()
