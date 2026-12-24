import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
from test_ruthless import Conn
from bot.config import settings
from bot import database as db
from bot.handlers import dashboard, utility
from bot.utils import group_sync


def target(role="Member", status="Active", uid=22):
    return dict(id=2,telegram_id=uid,role_name=role,hierarchy_level={"Member":6,"Founder":1,"Administrator":4}[role],status=status,display_name="New",member_code="RTH-0022")


class StaffV121Tests(unittest.IsolatedAsyncioTestCase):
    async def test_config_authority_matrix(self):
        actor=S(id=91);adm={"hierarchy_level":4};head={"hierarchy_level":3}
        self.assertTrue(dashboard.can_set_config(actor,adm,"anti_flood"))
        self.assertFalse(dashboard.can_set_config(actor,adm,"auto_backup"))
        self.assertFalse(dashboard.can_set_config(actor,adm,"circle_rules"))
        self.assertTrue(dashboard.can_set_config(actor,head,"circle_rules"))
        self.assertTrue(dashboard.can_set_config(S(id=settings.owner_id),adm,"auto_backup"))
        self.assertFalse(dashboard.can_set_config(actor,adm,"unrecognized"))

    async def test_direct_config_denies_owner_setting_and_rules(self):
        for key in ("auto_backup","circle_rules"):
            reply=AsyncMock()
            ctx=S(args=[key,"off"],user_data={"member":{"hierarchy_level":4}})
            upd=S(effective_user=S(id=91),effective_chat=S(type="private"),message=S(reply_text=reply))
            with patch.object(db,"POOL",Conn()),patch.object(utility,"set_dynamic_setting",AsyncMock()) as setter:
                await utility.setconfig_cmd.__wrapped__(upd,ctx)
                setter.assert_not_awaited()
                self.assertIn("ditolak",reply.await_args.args[0])

    async def test_role_options_exclude_false_founder_and_inactive(self):
        ctx=S(bot=S(get_chat_member=AsyncMock(return_value=S(status="member"))))
        op=S(id=settings.owner_id)
        with patch.object(utility,"registration_block_reason",AsyncMock(return_value=None)):
            options,_=await utility.role_assignment_options(ctx,op,{"hierarchy_level":2},target())
            self.assertNotIn("Founder",options)
            self.assertIn("Administrator",options)
            options,_=await utility.role_assignment_options(ctx,op,{"hierarchy_level":2},target(status="Left"))
            self.assertEqual(options,[])
            options,_=await utility.role_assignment_options(ctx,op,{"hierarchy_level":2},target(role="Founder"))
            self.assertEqual(options,["Member"])

    async def test_role_options_dont_overwrite_operator_or_promote_restricted(self):
        ctx=S(bot=S(get_chat_member=AsyncMock(return_value=S(status="restricted",is_member=True))))
        with patch.object(utility,"registration_block_reason",AsyncMock(return_value=None)),patch.object(utility,"can_manage_mute",AsyncMock(return_value=True)):
            options,_=await utility.role_assignment_options(ctx,S(id=95),{"hierarchy_level":1},target(uid=settings.owner_id))
            self.assertEqual(options,[])
            options,_=await utility.role_assignment_options(ctx,S(id=95),{"hierarchy_level":1},target())
            self.assertEqual(options,["Member"])

    async def test_exact_rights_mismatch_is_not_success(self):
        rights=group_sync.rights_for_role("Co-Founder")
        rights["can_restrict_members"]=True
        bot=S(get_me=AsyncMock(return_value=S(id=99)),
              get_chat_member=AsyncMock(side_effect=[S(status="member"),S(status="administrator",can_promote_members=True),
                 S(status="administrator",custom_title="Co-Founder",**rights)]),
              promote_chat_member=AsyncMock(),set_chat_administrator_custom_title=AsyncMock())
        ok,note=await group_sync.sync_telegram_group_admin(S(bot=bot),22,"Co-Founder")
        self.assertFalse(ok)
        self.assertIn("Restrict Members",note)

    async def test_noneditable_admin_mismatch_does_not_mutate(self):
        rights=group_sync.rights_for_role("Administrator")
        rights["can_promote_members"]=True
        bot=S(get_me=AsyncMock(return_value=S(id=99)),
              get_chat_member=AsyncMock(side_effect=[S(status="administrator",can_be_edited=False,**rights),
                  S(status="administrator",can_promote_members=True)]),
              promote_chat_member=AsyncMock())
        ok,note=await group_sync.sync_telegram_group_admin(S(bot=bot),22,"Administrator")
        self.assertFalse(ok)
        bot.promote_chat_member.assert_not_awaited()

    async def test_no_internal_promotion_when_native_fails(self):
        rec=target()
        conn=Conn()
        ctx=S(bot=S(),args=["RTH-0022","Administrator"],user_data={"member":{"hierarchy_level":2}})
        reply=AsyncMock()
        upd=S(effective_user=S(id=settings.owner_id),effective_chat=S(type="private"),message=S(reply_text=reply,reply_to_message=None))
        with patch.object(db,"POOL",conn),patch.object(utility,"resolve_target_member",AsyncMock(return_value=rec)),patch.object(utility,"role_assignment_options",AsyncMock(return_value=(["Administrator"],""))),patch.object(utility,"sync_telegram_group_admin",AsyncMock(return_value=(False,"Tidak bisa"))),patch.object(utility,"log_moderation_action",AsyncMock()):
            await utility._role_command(upd,ctx)
        self.assertFalse(any("UPDATE users" in q for q,_ in conn.queries))
        self.assertIn("Role bot tidak dinaikkan",reply.await_args.args[0])

    async def test_db_promotion_follows_verified_native_sync(self):
        conn=Conn()
        ctx=S(bot=S(),args=["RTH-0022","Administrator"],user_data={"member":{"hierarchy_level":2}})
        upd=S(effective_user=S(id=settings.owner_id),effective_chat=S(type="private"),message=S(reply_text=AsyncMock(),reply_to_message=None))
        async def verify(*args):
            self.assertFalse(any("UPDATE users" in q for q,_ in conn.queries))
            return True,"Cocok"
        with patch.object(db,"POOL",conn),patch.object(utility,"resolve_target_member",AsyncMock(return_value=target())),patch.object(utility,"role_assignment_options",AsyncMock(return_value=(["Administrator"],""))),patch.object(utility,"sync_telegram_group_admin",AsyncMock(side_effect=verify)),patch.object(utility,"log_moderation_action",AsyncMock()):
            await utility._role_command(upd,ctx)
        self.assertTrue(any("UPDATE users" in q for q,_ in conn.queries))

    async def test_search_retains_scope_at_zero_and_escape(self):
        conn=S(fetch=AsyncMock(return_value=[{"id":2,"member_code":"RTH-0022","display_name":"Name","status":"Restricted"}]))
        ctx=S(user_data={"staff_list_scope":{"restricted":True,"search":"foo_","offset":6,"role":"Member"}})
        _,kb=await dashboard._render_staff_list(conn,ctx)
        self.assertEqual(conn.fetch.await_args.args[1:],("%foo\\_%","sanctions",6,"Member"))
        self.assertIn("dash:page:0",str(kb))
        dashboard._staff_scope(ctx)["offset"]=0
        await dashboard._render_staff_list(conn,ctx)
        self.assertEqual(conn.fetch.await_args.args[1:],("%foo\\_%","sanctions",0,"Member"))

if __name__=="__main__":unittest.main()
