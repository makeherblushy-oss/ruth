import os
import asyncio
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
from datetime import datetime, timezone
from telegram import ChatPermissions

# Offline fixtures only; never use a production token/database.
for k,v in {
    "BOT_TOKEN":"123:offline-fixture","DATABASE_URL":"postgresql://offline",
    "OWNER_ID":"1","MAIN_GROUP_ID":"-100","LOG_GROUP_ID":"-200","ALLOWED_GROUP_IDS":"-100,-200",
    "CIRCLE_NAME":"RUTHLESS","MEMBER_ID_PREFIX":"RTH","TIMEZONE":"Asia/Jakarta",
    "MAX_WARNINGS":"3","DEFAULT_MUTE_MINUTES":"30","ANTI_FLOOD_LIMIT":"5","ANTI_FLOOD_WINDOW_SEC":"10"
}.items():
    os.environ[k]=v

from bot import database as db
from bot.moderation_service import can_target,can_assign,change_restriction
from bot.lifecycle import ensure_registered
from bot.handlers.member_callbacks import member_home_keyboard
from bot.handlers.dashboard import build_dashboard_home_keyboard,_import_check
from bot.utils.panel_flow import valid_panel,begin,flow_valid
from bot.utils.card_generator import generate_member_card
import main

class Conn:
    def __init__(self):
        self.queries=[];self.existing=None
    def acquire(self):return self
    def transaction(self):return self
    async def __aenter__(self):return self
    async def __aexit__(self,*a):pass
    async def execute(self,q,*args):self.queries.append((q,args))
    async def fetchval(self,q,*args):
        self.queries.append((q,args))
        if "member_code_highwater" in q:return "6"
        if "MAX(substring" in q:return 6
        if "RETURNING id" in q:return 7
        if "FROM roles" in q:return 6
        if "FROM moderation_operations o" in q:return None
        return 1
    async def fetchrow(self,q,*args):return self.existing

class FakeBot:
    def __init__(self,state="restricted",reject=False,right=True):
        self.state=state;self.reject=reject;self.right=right;self.calls=[]
    async def get_me(self):return S(id=99)
    async def get_chat(self,chat):return S(permissions=ChatPermissions.all_permissions())
    async def get_chat_member(self,chat,uid):
        if uid==99:return S(status="administrator",can_restrict_members=self.right)
        return S(status=self.state,is_member=True,user=S(id=uid,is_bot=False,full_name="Fixture"),can_send_messages=self.state=="member")
    async def restrict_chat_member(self,chat,user_id,permissions,**kw):
        self.calls.append(permissions)
        if self.reject:raise RuntimeError("API denied")
        self.state="member" if permissions.can_send_messages else "restricted"
    async def ban_chat_member(self,chat,uid):self.state="kicked"
    async def unban_chat_member(self,chat,uid,**kw):self.state="left"

class RuthTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn=Conn();self.orig=db.POOL;db.POOL=self.conn
    async def asyncTearDown(self):db.POOL=self.orig

    async def test_owner_unmute_success_and_verify(self):
        b=FakeBot()
        result=await change_restriction(b,-100,2,"unmute",actor_id=1)
        self.assertTrue(result.ok);self.assertTrue(b.calls[0].can_send_photos)
        self.assertTrue(any("UPDATE memberships" in q for q,a in self.conn.queries))

    async def test_unmute_api_denied_does_not_write_active(self):
        result=await change_restriction(FakeBot(reject=True),-100,2,"unmute",actor_id=1)
        self.assertFalse(result.ok)
        self.assertFalse(any("UPDATE memberships" in q for q,a in self.conn.queries))

    async def test_no_restrict_privilege(self):
        b=FakeBot(right=False)
        result=await change_restriction(b,-100,2,"unmute",actor_id=1)
        self.assertFalse(result.ok);self.assertEqual(b.calls,[])

    async def test_admin_cannot_mute_or_unmute(self):
        b=FakeBot()
        self.assertFalse((await change_restriction(b,-100,2,"mute",actor_id=3)).ok)
        self.assertFalse((await change_restriction(b,-100,2,"unmute",actor_id=3)).ok)
        self.assertEqual(b.calls,[])

    async def test_native_group_owner_can_unmute(self):
        class OwnerBot(FakeBot):
            async def get_chat_member(self,chat,uid):
                if uid==3:return S(status="creator")
                return await super().get_chat_member(chat,uid)
        self.assertTrue((await change_restriction(OwnerBot(),-100,2,"unmute",actor_id=3)).ok)

    async def test_wrong_chat_and_owner_protected(self):
        self.assertFalse((await change_restriction(FakeBot(),-999,2,"mute",actor_id=1)).ok)
        self.assertFalse((await change_restriction(FakeBot(),-100,1,"mute",actor_id=2)).ok)

    async def test_target_admin_protected(self):
        self.assertFalse((await change_restriction(FakeBot(state="administrator"),-100,2,"mute",actor_id=1)).ok)

    async def test_mute_then_unmute(self):
        b=FakeBot("member")
        self.assertTrue((await change_restriction(b,-100,2,"mute",actor_id=1)).ok)
        self.assertEqual(b.state,"restricted")
        self.assertTrue((await change_restriction(b,-100,2,"unmute",actor_id=1)).ok)

    async def test_hierarchy(self):
        owner=S(id=1);mod=S(id=3);target={"telegram_id":2,"hierarchy_level":2}
        self.assertFalse(can_target(owner,{},target))
        self.assertTrue(can_target(owner,{},{"telegram_id":4,"hierarchy_level":6}))
        self.assertFalse(can_target(mod,{"hierarchy_level":5},target))
        self.assertFalse(can_assign(mod,{"hierarchy_level":5},target,6))
        self.assertFalse(can_target(mod,{"hierarchy_level":5},{"telegram_id":1,"hierarchy_level":6}))

    async def test_register_new(self):
        u=S(id=2,username="test",full_name="Test",first_name="Test")
        code,new=await ensure_registered(u,activate=True)
        self.assertEqual(code,"RTH-0007");self.assertTrue(new)
        self.assertTrue(any("INSERT INTO memberships" in q for q,a in self.conn.queries))

    async def test_existing_id_and_custom_profile_not_reset(self):
        self.conn.existing={"id":2,"member_code":"RTH-0002"}
        code,new=await ensure_registered(S(id=2,username="updated",full_name="Changed",first_name="Changed"),activate=True)
        self.assertEqual(code,"RTH-0002");self.assertFalse(new)
        self.assertFalse(any("INSERT INTO users" in q or "display_name=" in q for q,a in self.conn.queries))

    async def test_import_skips_nonmembers(self):
        ctx=S(bot=FakeBot(state="left"))
        self.assertEqual(await _import_check(ctx,[2,3]),[])
        ctx=S(bot=FakeBot(state="member"))
        self.assertEqual(len(await _import_check(ctx,[2,3])),2)

    async def test_gate_registers_after_verified(self):
        self.conn.existing={"nonce":"abc","completed_at":None}
        user=S(id=2,first_name="Test",mention_html=lambda:"Test")
        q=S(data="vgate:abc:2",message=S(chat_id=-100),from_user=user,
            answer=AsyncMock(),edit_message_text=AsyncMock())
        ctx=S(bot=FakeBot())
        ctx.bot.send_message=AsyncMock()
        with patch.object(main,"get_member_record",AsyncMock(return_value=None)),patch.object(main,"ensure_registered",AsyncMock(return_value=("RTH-0002",True))) as register,patch.object(main.greetings,"dispatch_greeting",AsyncMock()):
            await main.verification_gate_callback(S(callback_query=q),ctx)
            register.assert_awaited_once()
            self.assertEqual(ctx.bot.state,"member")

    async def test_gate_refuses_wrong_user(self):
        q=S(data="vgate:abc:2",message=S(chat_id=-100),from_user=S(id=3),answer=AsyncMock())
        with patch.object(main,"ensure_registered",AsyncMock()) as register:
            await main.verification_gate_callback(S(callback_query=q),S(bot=FakeBot()))
            register.assert_not_called()

    async def test_panel_scope(self):
        ctx=S(user_data={"ui_panel_chat_id":2,"ui_panel_msg_id":3})
        q=S(message=S(chat=S(type="private"),chat_id=2,message_id=3))
        self.assertTrue(valid_panel(q,ctx))
        q.message.chat.type="supergroup"
        self.assertFalse(valid_panel(q,ctx))
        q.message.chat.type="private";q.message.message_id=9
        self.assertFalse(valid_panel(q,ctx))

    async def test_form_scope(self):
        ctx=S(user_data={});q=S(message=S(chat_id=2))
        begin(ctx,"mem_awaiting","name",q)
        self.assertIsNotNone(flow_valid(ctx,"mem_awaiting",2))
        self.assertIsNone(flow_valid(ctx,"mem_awaiting",3))

    async def test_home_compact_role(self):
        with patch("bot.handlers.christmas.seasonal",return_value=False):
            ordinary=member_home_keyboard({"hierarchy_level":6,"status":"Active"})
            staff=member_home_keyboard({"hierarchy_level":2,"status":"Active"})
        self.assertEqual(len(ordinary.inline_keyboard),2)
        self.assertEqual(len(staff.inline_keyboard),3)
        self.assertTrue(all(len(row)<=2 for row in build_dashboard_home_keyboard().inline_keyboard))

    async def test_card_png(self):
        b=generate_member_card(member={"member_code":"RTH-0002","display_name":"A very long member display name "*4,
            "role_name":"Head Administrator","joined_at":datetime.now(timezone.utc)})
        self.assertEqual(b.read(8),b"\x89PNG\r\n\x1a\n")
if __name__=="__main__":unittest.main()
