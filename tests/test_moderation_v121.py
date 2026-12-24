import json
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
from telegram import ChatPermissions
from test_ruthless import Conn, FakeBot
from bot import database as db
from bot.moderation_service import change_restriction, sync_actual_state
from bot.handlers import moderation
from bot.utils import permissions
import main

class Conn2(Conn):
    def __init__(self):
        super().__init__()
        self.snapshot=None
    async def fetchval(self,q,*args):
        if "SELECT previous_permissions" in q:
            return self.snapshot
        if "INSERT INTO moderation_operations" in q:
            self.queries.append((q,args))
            if args[3]=="mute":
                self.snapshot=args[-1]
            return 7
        return await super().fetchval(q,*args)

class ModRegression(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn=Conn2()
        self.original=db.POOL
        db.POOL=self.conn
    async def asyncTearDown(self):
        db.POOL=self.original
    async def test_restore_custom_media_restriction(self):
        class MediaBot(FakeBot):
            def __init__(self):
                super().__init__("restricted")
                self.rights=ChatPermissions(can_send_messages=True,can_send_photos=False)
            async def get_chat_member(self,chat,uid):
                if uid==99:return await super().get_chat_member(chat,uid)
                return S(status=self.state,is_member=True,**self.rights.to_dict())
            async def restrict_chat_member(self,chat,user_id,permissions,**kw):
                self.calls.append(permissions)
                self.rights=permissions
                self.state="restricted"
        b=MediaBot()
        self.assertTrue((await change_restriction(b,-100,2,"mute",actor_id=1)).ok)
        self.assertTrue((await change_restriction(b,-100,2,"unmute",actor_id=1)).ok)
        self.assertTrue(b.calls[-1].can_send_messages)
        self.assertFalse(b.calls[-1].can_send_photos)
    async def test_partial_kick_is_banned_and_recoverable(self):
        class Partial(FakeBot):
            async def unban_chat_member(self,*a,**kw):
                raise RuntimeError("failed")
        res=await change_restriction(Partial("member"),-100,2,"kick",actor_id=1)
        self.assertFalse(res.ok)
        self.assertIn("masih diban",res.message)
        self.assertTrue(any("UPDATE memberships" in q and args[0]=="Banned" for q,args in self.conn.queries))
    async def test_left_unmute_not_success(self):
        b=FakeBot("left")
        self.assertFalse((await change_restriction(b,-100,2,"unmute",actor_id=1)).ok)
        self.assertFalse(b.calls)
    async def test_reconcile_media_only(self):
        b=S(get_chat_member=AsyncMock(return_value=S(status="restricted",is_member=True,can_send_messages=True)))
        await sync_actual_state(b,2,-100)
        self.assertTrue(any("UPDATE memberships" in q and args[0]=="Active" for q,args in self.conn.queries))
    async def test_commands_cancel_all_scoped_inputs_not_draft(self):
        ctx=S(user_data={"mem_awaiting":{},"admin_awaiting":{},"unsent_draft":{"input":"body","previewed":True,"body":"keep"}})
        await main.cancel_interactive_on_command(None,ctx)
        self.assertEqual(ctx.user_data,{"unsent_draft":{"body":"keep"}})
    async def test_warning_argument_member_private_is_denied(self):
        rec={"id":5,"telegram_id":5,"status":"Active","hierarchy_level":6}
        msg=S(reply_text=AsyncMock())
        upd=S(message=msg,effective_user=S(id=5),effective_chat=S(type="private"))
        ctx=S(args=["RTH-0010"],user_data={},bot=S())
        with patch.object(permissions,"get_member_record",AsyncMock(return_value=rec)),patch.object(permissions,"refresh_member_access",AsyncMock(return_value=(rec,None,S(status="member")))),patch.object(moderation,"resolve_target_member",AsyncMock(return_value={"telegram_id":10})):
            await moderation.warnings_cmd(upd,ctx)
        self.assertIn("milikmu sendiri",msg.reply_text.await_args.args[0])
    async def test_report_only_private(self):
        rec={"id":5,"telegram_id":5,"status":"Active","hierarchy_level":6}
        msg=S(reply_text=AsyncMock())
        upd=S(message=msg,effective_user=S(id=5),effective_chat=S(type="supergroup"))
        with patch.object(permissions,"get_member_record",AsyncMock(return_value=rec)),patch.object(permissions,"refresh_member_access",AsyncMock(return_value=(rec,None,S(status="member")))):
            await moderation.report_cmd(upd,S(args=["private"],user_data={},bot=S()))
        self.assertIn("privat",msg.reply_text.await_args.args[0])
        self.assertFalse(any("INSERT INTO reports" in q for q,a in self.conn.queries))
