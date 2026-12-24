"""Regression tests: failed gate visibility, durable acknowledged restriction.
All calls are simulated; no Telegram or production database is contacted.
"""
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,patch
from test_ruthless import Conn
from test_membership_v121 import native
from bot import database as db
from bot.handlers.dashboard import _import_check
import main

class GateDiagnosticTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.old=db.POOL;self.conn=Conn();db.POOL=self.conn
    async def asyncTearDown(self):
        db.POOL=self.old

    async def test_import_pending_explains_reason_without_registering(self):
        self.conn.existing={"nonce":"secret-fixture","restriction_state":"planned"}
        rejected=[]
        ctx=S(bot=S(get_chat_member=AsyncMock(return_value=native("restricted",text=False))))
        result=await _import_check(ctx,[77],rejected=rejected)
        self.assertEqual(result,[])
        self.assertIn("Gate belum selesai",rejected[0][1])
        self.assertIn("belum terkonfirmasi",rejected[0][1])
        self.assertNotIn("secret-fixture",rejected[0][1])

    async def test_import_api_failure_has_reason(self):
        rejected=[]
        ctx=S(bot=S(get_chat_member=AsyncMock(side_effect=RuntimeError("API"))))
        self.assertEqual(await _import_check(ctx,[77],rejected=rejected),[])
        self.assertIn("belum dapat dicek",rejected[0][1])

    async def test_acknowledged_gate_survives_read_failure(self):
        update=S(effective_chat=S(id=-100),chat_member=S(old_chat_member=native("left"),new_chat_member=native()))
        bot=S(get_chat_member=AsyncMock(side_effect=[native(),RuntimeError("timeout")]),
              restrict_chat_member=AsyncMock(return_value=True),send_message=AsyncMock())
        with patch.object(main,"get_dynamic_setting",AsyncMock(return_value="on")),patch.object(main,"get_member_record",AsyncMock(return_value=None)):
            await main.track_chat_member_updates(update,S(bot=bot))
        bot.restrict_chat_member.assert_awaited_once()
        self.assertTrue(any("restriction_state='applied'" in q for q,a in self.conn.queries))
        self.assertIn("cek pembatasan aktual",bot.send_message.await_args_list[0].kwargs["text"])

    async def test_acknowledged_session_can_restore_but_unknown_cannot(self):
        user=native().user
        for state,wanted in (("applied",True),("planned",False)):
            self.conn.existing={"nonce":"foo","completed_at":None,"restriction_state":state,"previous_permissions":'{"kind":"default"}'}
            q=S(data="vgate:foo:77",from_user=user,message=S(chat_id=77),answer=AsyncMock(),edit_message_text=AsyncMock())
            bot=S(get_chat_member=AsyncMock(side_effect=[native("restricted",text=False),native()]),
                restrict_chat_member=AsyncMock(return_value=True),send_message=AsyncMock())
            with patch.object(main,"get_member_record",AsyncMock(return_value=None)),patch.object(main,"ensure_registered",AsyncMock(return_value=("RTH-0028",True))) as register,patch.object(main.greetings,"dispatch_greeting",AsyncMock()):
                await main.verification_gate_callback(S(callback_query=q),S(bot=bot))
            self.assertEqual(bot.restrict_chat_member.await_count,int(wanted))
            self.assertEqual(register.await_count,int(wanted))

    async def test_retry_verifies_eventual_restriction(self):
        bot=S(get_chat_member=AsyncMock(side_effect=[native(),native("restricted",text=False)]))
        with patch.object(main.asyncio,"sleep",AsyncMock()):
            self.assertEqual((await main._confirm_gate_restriction(bot,-100,77)).status,"restricted")
        self.assertEqual(bot.get_chat_member.await_count,2)
