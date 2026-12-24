"""Board tests do not use the production database, Telegram, or a live renderer."""
import asyncio
import io
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
from PIL import Image
from telegram.ext import ApplicationHandlerStop

# Existing suite supplies offline settings before importing bot modules.
import test_ruthless
from bot import database as db
from bot.handlers import christmas_board as b, member_callbacks as m
import main


class Conn:
    def __init__(self):
        self.fetchrow=AsyncMock(return_value=None)
        self.fetchval=AsyncMock(return_value=0)
        self.fetch=AsyncMock(return_value=[])
        self.execute=AsyncMock(return_value="DELETE 1")
    def acquire(self):return self
    def transaction(self,*a,**kw):return self
    async def __aenter__(self):return self
    async def __aexit__(self,*a):return False


class ChristmasBoardTest(unittest.IsolatedAsyncioTestCase):
    def test_photo_thumbnail_and_caption_limits(self):
        raw=io.BytesIO()
        Image.effect_noise((1200,800),100).convert("RGB").save(raw,"JPEG",quality=95)
        payload=b.thumbnail(raw.getvalue())
        self.assertLessEqual(len(payload),b.MAX_THUMBNAIL)
        with Image.open(io.BytesIO(payload)) as photo:
            self.assertEqual(photo.format,"JPEG")
            self.assertLessEqual(max(photo.size),900)
            self.assertFalse(photo.getexif())
        with self.assertRaises(ValueError):
            b.thumbnail(b"not image")
        self.assertEqual(b.valid_caption(" <hello> "),"<hello>")
        self.assertIsNone(b.valid_caption("a"*121))
        self.assertIsNone(b.valid_caption(" "))

    async def test_cap_and_idempotent_upsert(self):
        conn=Conn()
        conn.fetchval.return_value=b.MAX_ENTRIES
        self.assertFalse(await b._save(conn,7,"hello",b"jpeg"))
        self.assertEqual(conn.execute.await_count,1)
        self.assertIn("advisory_xact_lock",conn.execute.await_args.args[0])
        conn.fetchrow.return_value={"user_id":7}
        self.assertTrue(await b._save(conn,7,"hello",b"jpeg"))
        self.assertIn("IS DISTINCT FROM",conn.execute.await_args.args[0])
        self.assertEqual(conn.execute.await_args.args[1:],(2026,7,"hello",b"jpeg","solo","auto"))

    async def test_photo_caption_preview_no_write_until_confirm(self):
        conn=Conn()
        ctx=S(user_data={"ui_panel_msg_id":9,"ui_panel_chat_id":17},bot=S(send_document=AsyncMock(),send_photo=AsyncMock()))
        q=S(from_user=S(id=17),message=S(chat_id=17,message_id=9))
        rec={"id":3,"status":"Active","display_name":"Member"}
        msg=S(chat_id=17,document=S(mime_type="image/png",file_name="a.png",file_id="temp",file_size=100),
              photo=[],media_group_id=None,text=None,reply_text=AsyncMock())
        upd=S(message=msg,effective_user=S(id=17),effective_chat=S(type="private",id=17))
        with patch.object(db,"POOL",conn),patch.object(b.christmas,"seasonal",return_value=True),patch.object(b.christmas,"available",return_value=True),patch.object(b,"_active",AsyncMock(return_value=rec)),patch.object(b.christmas,"_download",AsyncMock(return_value=b"raw")),patch.object(b,"thumbnail",return_value=b"compressed"),patch("bot.utils.christmas_board_render.render_polaroid",return_value=b"preview"),patch.object(b,"edit_tracked_panel",AsyncMock()):
            _,kb=await b.action(q,ctx,"mem:board:write")
            self.assertIn("Together",str(kb))
            await b.action(q,ctx,"mem:board:mode:together")
            await b.action(q,ctx,"mem:board:shape:together:landscape")
            flow=ctx.user_data["mem_awaiting"]
            with patch.object(m,"get_member_record",AsyncMock(return_value=rec)):
                with self.assertRaises(ApplicationHandlerStop):
                    await main.route_interactive_text_inputs(upd,ctx)
            self.assertEqual(flow["kind"],"christmas_board_caption")
            self.assertEqual(flow["photo"],b"compressed")
            msg.document=None;msg.text="Happy Christmas"
            await b.handle_input(upd,ctx,flow)
            self.assertEqual(flow["kind"],"christmas_board_confirm")
            ctx.bot.send_photo.assert_awaited_once()
            conn.execute.assert_not_awaited()
            text,_=await b.action(q,ctx,"mem:board:confirm",flow)
            self.assertIn("tertempel",text)
            self.assertIn("ON CONFLICT",conn.execute.await_args.args[0])
            self.assertEqual(conn.execute.await_args.args[-2:],("together","landscape"))

    async def test_view_fresh_and_delete_after_close(self):
        conn=Conn()
        rec={"id":3,"status":"Active","display_name":"Member"}
        ctx=S(user_data={},bot=S(send_document=AsyncMock()))
        q=S(from_user=S(id=17),message=S(chat_id=17,message_id=9))
        with patch.object(db,"POOL",conn),patch.object(b.christmas,"seasonal",return_value=False),patch.object(b.christmas,"available",return_value=True),patch.object(b,"_active",AsyncMock(return_value=rec)),patch.object(b,"_render",return_value=b"<html>mading</html>") as render,patch.object(b,"get_member_record",AsyncMock(return_value=rec)):
            await b.action(q,ctx,"mem:board:view")
            conn.fetch.assert_awaited_once()
            render.assert_called_once()
            ctx.bot.send_document.assert_awaited_once()
            self.assertNotIn("Tempel",str(b.home()[1]))
            own={"user_id":3,"updated_at":datetime.now(timezone.utc)}
            conn.fetchrow.return_value=own
            await b.action(q,ctx,"mem:board:delete")
            flow=ctx.user_data["mem_awaiting"]
            with patch.object(b,"_active",AsyncMock(return_value=None)):
                text,_=await b.action(q,ctx,"mem:board:delete_confirm",flow)
                self.assertIn("dihapus",text)
            self.assertEqual(conn.execute.await_args.args[1:3],(2026,3))

    async def test_view_requires_live_membership(self):
        ctx=S(bot=S(send_document=AsyncMock()),user_data={})
        q=S(from_user=S(id=17),message=S(chat_id=17,message_id=9))
        with patch.object(b,"_active",AsyncMock(return_value=None)):
            text,_=await b.action(q,ctx,"mem:board:view")
            self.assertIn("aktif",text)
        ctx.bot.send_document.assert_not_awaited()

    def test_staff_native_role_check(self):
        rec={"status":"Active","hierarchy_level":3}
        self.assertTrue(b._staff_allowed(rec,S(status="administrator"),17))
        self.assertFalse(b._staff_allowed(rec,S(status="member"),17))
        self.assertFalse(b._staff_allowed({"status":"Active","hierarchy_level":5},S(status="administrator"),17))
