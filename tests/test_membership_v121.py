"""Membership access, safe retry and reconciliation regressions."""
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
from test_ruthless import Conn
from bot import database as db
from bot import lifecycle
from bot.handlers import member
from bot.utils import permissions
import main


def native(status="member", *, text=True, uid=77, username=None):
    return S(status=status,is_member=True,can_send_messages=text,
             user=S(id=uid,username=username,is_bot=False,first_name="Fixture",
                    full_name="Fixture",mention_html=lambda:"Fixture"))


class MembershipTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn=Conn()
        self.original=db.POOL
        db.POOL=self.conn
        self.user=native().user
        self.rec=dict(id=2,telegram_id=77,member_code="RTH-0027",username="old",
                      status="Inactive",display_name="Custom",role_name="Member",hierarchy_level=6)

    async def asyncTearDown(self):
        db.POOL=self.original

    async def test_native_text_permissions_are_canonical(self):
        for result,want in ((native(),"Active"),(native("restricted"),"Active"),
                            (native("restricted",text=False),"Restricted"),
                            (native("left"),"Left"),(native("kicked"),"Banned")):
            self.assertEqual(lifecycle.classify_membership(result),want)

    async def test_start_and_register_restore_eligible_inactive_without_new_id(self):
        message=S(reply_text=AsyncMock(return_value=S(message_id=5,chat_id=77)))
        update=S(message=message,effective_user=self.user,effective_chat=S(type="private"))
        ctx=S(bot=S(get_chat_member=AsyncMock(return_value=native("restricted"))),user_data={})
        with patch.object(member,"get_member_record",AsyncMock(return_value=self.rec)),patch.object(member,"ensure_registered",AsyncMock()) as allocate:
            await member.start_cmd(update,ctx)
            self.assertIn("RTH-0027",message.reply_text.await_args.args[0])
            await member.register_cmd(update,ctx)
            self.assertIn("RTH-0027",message.reply_text.await_args.args[0])
            allocate.assert_not_awaited()
        self.assertTrue(any("INSERT INTO memberships" in q and a==(77,"Active") for q,a in self.conn.queries))
        self.assertTrue(any("UPDATE users SET username" in q and a==(None,77) for q,a in self.conn.queries))

    async def test_active_db_member_cannot_access_after_native_leave_or_api_failure(self):
        protected=AsyncMock()
        # AsyncMock lacks __name__, use a named handler fixture.
        async def action(update,context):await protected()
        wrapped=permissions.require_member(action)
        u=S(message=S(reply_text=AsyncMock()),effective_user=self.user)
        c=S(bot=S(get_chat_member=AsyncMock(side_effect=[native("left"), RuntimeError("API")])),user_data={})
        with patch.object(permissions,"get_member_record",AsyncMock(return_value={**self.rec,"status":"Active"})):
            await wrapped(u,c);await wrapped(u,c)
        protected.assert_not_awaited()
        self.assertEqual(u.message.reply_text.await_count,2)

    async def test_native_active_never_reactivates_banned_or_active_sanction(self):
        ctx=S(get_chat_member=AsyncMock(return_value=native()))
        rec,reason,_=await lifecycle.refresh_member_access(ctx,self.user,{**self.rec,"status":"Banned"})
        self.assertEqual(rec["status"],"Banned")
        self.assertEqual(reason,"muted")
        with patch.object(lifecycle,"active_sanction",AsyncMock(return_value=True)):
            rec,reason,_=await lifecycle.refresh_member_access(ctx,self.user,self.rec)
            self.assertEqual(reason,"muted")
            self.assertEqual(rec["status"],"Inactive")
        self.assertFalse(any("INSERT INTO memberships" in q for q,a in self.conn.queries))

    async def test_pending_gate_reissued_in_private_same_nonce(self):
        self.conn.existing={"nonce":"pending-token"}
        message=S(reply_text=AsyncMock())
        update=S(message=message,effective_user=self.user,effective_chat=S(type="private"))
        ctx=S(bot=S(get_chat_member=AsyncMock(return_value=native("restricted",text=False))),user_data={})
        with patch.object(member,"get_member_record",AsyncMock(return_value=None)),patch.object(member,"ensure_registered",AsyncMock()) as register:
            await member.start_cmd(update,ctx)
        register.assert_not_awaited()
        markup=message.reply_text.await_args.kwargs["reply_markup"]
        self.assertEqual(markup.inline_keyboard[0][0].callback_data,"vgate:pending-token:77")

    async def test_gate_db_failure_never_mutes(self):
        class Failing(Conn):
            async def execute(self,q,*args):
                if "INSERT INTO verification_sessions" in q:raise RuntimeError("DB failed")
                return await super().execute(q,*args)
        db.POOL=Failing()
        update=S(effective_chat=S(id=-100),chat_member=S(old_chat_member=native("left"),new_chat_member=native()))
        bot=S(get_chat_member=AsyncMock(return_value=native()),restrict_chat_member=AsyncMock(),send_message=AsyncMock())
        with patch.object(main,"get_dynamic_setting",AsyncMock(return_value="on")),patch.object(main,"get_member_record",AsyncMock(return_value=None)):
            await main.track_chat_member_updates(update,S(bot=bot))
        bot.restrict_chat_member.assert_not_awaited()

    async def test_gate_send_failure_keeps_durable_session(self):
        update=S(effective_chat=S(id=-100),chat_member=S(old_chat_member=native("left"),new_chat_member=native()))
        bot=S(get_chat_member=AsyncMock(side_effect=[native(),native("restricted",text=False)]),
              restrict_chat_member=AsyncMock(),send_message=AsyncMock(side_effect=RuntimeError("send failed")))
        with patch.object(main,"get_dynamic_setting",AsyncMock(return_value="on")),patch.object(main,"get_member_record",AsyncMock(return_value=None)):
            await main.track_chat_member_updates(update,S(bot=bot))
        bot.restrict_chat_member.assert_awaited_once()
        self.assertTrue(any("INSERT INTO verification_sessions" in q and "'planned'" in q for q,a in self.conn.queries))
        self.assertTrue(any("restriction_state='restricted'" in q for q,a in self.conn.queries))

    async def test_planned_unknown_mute_not_released_even_from_private_retry(self):
        self.conn.existing={"nonce":"abc","completed_at":None,"restriction_state":"planned"}
        q=S(data="vgate:abc:77",from_user=self.user,message=S(chat_id=77),answer=AsyncMock(),edit_message_text=AsyncMock())
        bot=S(get_chat_member=AsyncMock(return_value=native("restricted",text=False)),restrict_chat_member=AsyncMock())
        with patch.object(main,"get_member_record",AsyncMock(return_value=None)),patch.object(main,"ensure_registered",AsyncMock()) as register:
            await main.verification_gate_callback(S(callback_query=q),S(bot=bot))
        bot.restrict_chat_member.assert_not_awaited()
        register.assert_not_awaited()
        self.assertIn("staff",q.answer.await_args.args[0])

    async def test_native_restricted_to_restricted_text_access_reconciles(self):
        update=S(effective_chat=S(id=-100),chat_member=S(old_chat_member=native("restricted",text=False),new_chat_member=native("restricted")))
        with patch.object(main,"get_member_record",AsyncMock(return_value=self.rec)):
            await main.track_chat_member_updates(update,S(bot=S(get_chat_member=AsyncMock(return_value=native("restricted")))))
        self.assertTrue(any("INSERT INTO memberships" in q and a==(77,"Active") for q,a in self.conn.queries))

    async def test_staff_native_role_required_and_stale_founder_denied(self):
        handler=AsyncMock()
        async def action(update,context):await handler()
        wrapped=permissions.require_role("Administrator")(action)
        update=S(effective_user=self.user,message=S(reply_text=AsyncMock()))
        actor={**self.rec,"status":"Active","role_name":"Founder","hierarchy_level":1}
        ctx=S(bot=S(get_chat_member=AsyncMock(side_effect=[native("member"),native("administrator")])),user_data={})
        with patch.object(permissions,"get_member_record",AsyncMock(return_value=actor)):
            await wrapped(update,ctx);await wrapped(update,ctx)
        handler.assert_not_awaited()
        self.assertEqual(update.message.reply_text.await_count,2)

    async def test_reconcile_cursor_advances_despite_error_and_checks_active(self):
        class Batch(Conn):
            async def fetch(self,q,*args):
                return [{"id":100+i,"telegram_id":800+i} for i in range(args[2])]
        db.POOL=Batch()
        main._reconcile_cursor={False:0,True:0}
        with patch("bot.moderation_service.sync_actual_state",AsyncMock(side_effect=RuntimeError("API"))) as sync:
            await main.reconcile_restrictions(S(bot=S()))
        self.assertEqual(sync.await_count,80)
        self.assertEqual(main._reconcile_cursor,{False:159,True:119})
