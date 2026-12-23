"""Eligibility is based on text permission plus an actual completed join gate."""
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,patch
from test_ruthless import Conn
from bot import database as db
from bot.lifecycle import registration_block_reason
from bot.handlers import member,menfess

class AccessTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.old=db.POOL;self.conn=Conn();db.POOL=self.conn
        self.user=S(id=777,username="fixture",first_name="Fixture",full_name="Fixture")
        self.media_only=S(status="restricted",is_member=True,can_send_messages=True)
        self.muted=S(status="restricted",is_member=True,can_send_messages=False)
        self.normal=S(status="member")
    async def asyncTearDown(self):db.POOL=self.old

    async def test_member_and_media_only_can_register(self):
        self.assertIsNone(await registration_block_reason(self.normal,777))
        self.assertIsNone(await registration_block_reason(self.media_only,777))

    async def test_muted_left_banned_and_pending_do_not_register(self):
        self.assertEqual(await registration_block_reason(self.muted,777),"muted")
        self.assertEqual(await registration_block_reason(S(status="left"),777),"not_member")
        self.assertEqual(await registration_block_reason(S(status="kicked"),777),"not_member")
        self.conn.existing={"nonce":"pending"}
        self.assertEqual(await registration_block_reason(self.media_only,777),"pending_verification")
        self.assertEqual(await registration_block_reason(self.normal,777),"pending_verification")

    async def test_register_and_start_use_same_access(self):
        record={"status":"Active","display_name":"Fixture","member_code":"RTH-0077","role_name":"Member","hierarchy_level":6}
        msg=S(reply_text=AsyncMock(return_value=S(message_id=1,chat_id=777)))
        update=S(message=msg,effective_user=self.user,effective_chat=S(type="private"))
        ctx=S(bot=S(get_chat_member=AsyncMock(return_value=self.media_only)),user_data={})
        with patch.object(member,"get_member_record",AsyncMock(side_effect=[None,record])),patch.object(member,"ensure_registered",AsyncMock(return_value=("RTH-0077",True))) as register:
            await member.start_cmd(update,ctx)
            register.assert_awaited_once()
            self.assertIn("RTH-0077",msg.reply_text.await_args.args[0])
        with patch.object(member,"get_member_record",AsyncMock(return_value=None)),patch.object(member,"ensure_registered",AsyncMock(return_value=("RTH-0077",True))) as register:
            await member.register_cmd(update,ctx)
            register.assert_awaited_once()
            self.assertIn("RTH-0077",msg.reply_text.await_args.args[0])

    async def test_start_does_not_bypass_pending_verification(self):
        self.conn.existing={"nonce":"pending"}
        msg=S(reply_text=AsyncMock())
        update=S(message=msg,effective_user=self.user,effective_chat=S(type="private"))
        ctx=S(bot=S(get_chat_member=AsyncMock(return_value=self.media_only)),user_data={})
        with patch.object(member,"get_member_record",AsyncMock(return_value=None)),patch.object(member,"ensure_registered",AsyncMock()) as register:
            await member.start_cmd(update,ctx)
            register.assert_not_awaited()
            self.assertIn("Verifikasi masuk grup belum selesai",msg.reply_text.await_args.args[0])
