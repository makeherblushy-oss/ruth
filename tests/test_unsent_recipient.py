from types import SimpleNamespace as S
from unittest.mock import AsyncMock,patch
from datetime import datetime,timezone
import unittest
from test_ruthless import Conn
from bot import database as db
from bot.handlers import menfess as mf

class RecipientTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_live_matching_member_handle_resolves(self):
        class Store(Conn):
            async def fetch(self,q,*a):
                self.queries.append((q,a))
                return [{"telegram_id":222}]
        store=Store()
        live=S(status="member",user=S(username="TargetRP"))
        bot=S(get_chat_member=AsyncMock(return_value=live))
        with patch.object(db,"POOL",store):
            self.assertEqual(await mf.resolve_recipient(bot,111,"@targetrp"),{"id":222,"username":"TargetRP"})
            live.user.username="ChangedName"
            self.assertIsNone(await mf.resolve_recipient(bot,111,"@targetrp"))
            self.assertIsNone(await mf.resolve_recipient(bot,111,"https://t.me/targetrp"))
        self.assertTrue(any("m.status='Active'" in q and "u.telegram_id!=$2" in q for q,a in store.queries))

    async def test_photo_caption_combined_and_recipient_to_body_prompt(self):
        ctx=S(user_data={"ui_panel_chat_id":111,"ui_panel_msg_id":22},bot=S())
        d=mf.fresh(ctx);d.update(category="someone",input="recipient",panel=22)
        msg=S(text="@targetrp",photo=[],caption=None,chat_id=111,reply_text=AsyncMock())
        update=S(message=msg,effective_chat=S(type="private"),effective_user=S(id=111))
        with patch.object(mf,"get_member_record",AsyncMock(return_value={"status":"Active"})),patch.object(mf,"resolve_recipient",AsyncMock(return_value={"id":222,"username":"targetrp"})),patch.object(mf,"edit_tracked_panel",AsyncMock()) as edit:
            self.assertTrue(await mf.handle_input(update,ctx))
            self.assertEqual(d["recipient"]["username"],"targetrp");self.assertEqual(d["input"],"body")
            self.assertIn("Ketik pesan langsung",edit.await_args.args[2])
            msg.text=None;msg.photo=[S(file_id="photo-1",file_size=1024)];msg.caption="Nice to meet you.";msg.media_group_id=None
            self.assertTrue(await mf.handle_input(update,ctx))
            self.assertEqual(d["body"],"Nice to meet you.");self.assertEqual(d["photo"],"photo-1")
            self.assertIn("@targetrp",edit.await_args.args[2])
