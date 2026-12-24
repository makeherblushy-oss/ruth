import re
import json
import unittest
from unittest.mock import AsyncMock
from bot.utils.guides import send_manual,staff_guide_edition,GUIDE_NAMES,GUIDES_DIR

class GuideTest(unittest.IsolatedAsyncioTestCase):
    async def test_private_static_file(self):
        b=AsyncMock()
        ok=await send_manual(b,chat_id=123,actor_id=123,edition="member")
        self.assertTrue(ok)
        self.assertEqual(b.send_document.await_args.kwargs["chat_id"],123)
        self.assertEqual(b.send_document.await_args.kwargs["document"].filename,GUIDE_NAMES["member"])

    async def test_group_and_bad_path_denied(self):
        b=AsyncMock()
        self.assertFalse(await send_manual(b,chat_id=-100123,actor_id=123,edition="operator"))
        self.assertFalse(await send_manual(b,chat_id=123,actor_id=123,edition="../operator"))
        b.send_document.assert_not_awaited()

    def test_role_delivery(self):
        self.assertEqual(staff_guide_edition(operator=False,native_status="administrator"),"staff")
        self.assertEqual(staff_guide_edition(operator=False,native_status="creator"),"founder")
        self.assertEqual(staff_guide_edition(operator=True,native_status="member",full=True),"operator")
        self.assertIsNone(staff_guide_edition(operator=False,native_status="creator",full=True))
        self.assertIsNone(staff_guide_edition(operator=False,native_status="member"))

    def test_documents_physically_scoped(self):
        for edition,filename in GUIDE_NAMES.items():
            s=(GUIDES_DIR/filename).read_text()
            chapters=set(re.findall(r'<article id="([^"]+)"',s))
            copies=json.loads(re.search(r'const copies=(\{.*?\});',s,re.S).group(1))
            quizzes=json.loads(re.search(r'quizData=(\{.*?\});',s,re.S).group(1))
            self.assertEqual(chapters,set(copies))
            self.assertEqual(chapters,set(quizzes))
            if edition!="operator":
                self.assertFalse({"BACKUP_DEPLOY","IMPORT_ID","RAPIKAN_ID","ERROR"} & chapters)
            if edition in ("member","staff"):
                self.assertFalse({"AUDIT_UNSENT","MUTE"} & chapters)
            if edition=="member":
                self.assertNotIn("STAFF_PANEL",chapters)

    async def test_member_button_sends_only_member_edition(self):
        from types import SimpleNamespace as S
        from unittest.mock import patch
        from bot.handlers import member_callbacks
        from bot import database as db
        q=S(data="mem:guide",from_user=S(id=123),message=S(chat_id=123,message_id=1),answer=AsyncMock())
        ctx=S(bot=AsyncMock(),user_data={})
        with patch.object(db,"POOL",object()),patch.object(member_callbacks,"valid_panel",return_value=True),patch.object(member_callbacks,"get_member_record",AsyncMock(return_value={"status":"Restricted"})),patch.object(member_callbacks,"smart_render",AsyncMock()),patch("bot.utils.guides.send_manual",AsyncMock(return_value=True)) as send:
            await member_callbacks.member_callback(S(callback_query=q),ctx)
            send.assert_awaited_once_with(ctx.bot,chat_id=123,actor_id=123,edition="member")

    async def test_staff_and_founder_button_routes_without_operator_leak(self):
        from types import SimpleNamespace as S
        from unittest.mock import patch
        from bot import database as db
        from bot.handlers import dashboard
        from bot.config import settings
        for uid,status,action,expected in [(123,"administrator","dash:guide","staff"),(124,"creator","dash:guide","founder"),(123,"administrator","dash:guide_operator",None),(settings.owner_id,"administrator","dash:guide_operator","operator")]:
            q=S(data=action,from_user=S(id=uid),message=S(chat_id=uid,message_id=1),answer=AsyncMock())
            ctx=S(bot=AsyncMock(),user_data={})
            rec={"status":"Active","hierarchy_level":4}
            with patch.object(db,"POOL",object()),patch.object(dashboard,"valid_panel",return_value=True),patch.object(dashboard,"get_member_record",AsyncMock(return_value=rec)),patch.object(dashboard,"staff_record",AsyncMock(return_value=rec)),patch.object(dashboard,"get_native_role",AsyncMock(return_value=S(status=status))),patch.object(dashboard,"smart_render",AsyncMock()),patch("bot.utils.guides.send_manual",AsyncMock(return_value=True)) as send:
                await dashboard.dashboard_callback(S(callback_query=q),ctx)
                if expected:
                    send.assert_awaited_once_with(ctx.bot,chat_id=uid,actor_id=uid,edition=expected)
                else:
                    send.assert_not_awaited()
