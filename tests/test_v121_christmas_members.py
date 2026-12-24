"""Offline regression tests for V1.2.1 Christmas and Member Hub."""
import asyncio
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch

from test_christmas import app_context
from bot.handlers import christmas as c, member_callbacks as m


class ChristmasMemberRegression(unittest.IsolatedAsyncioTestCase):
    async def test_live_membership_requires_api_and_text_access(self):
        bot=S(get_chat_member=AsyncMock())
        ctx=S(bot=bot)
        with patch.object(c,"get_member_record",AsyncMock(return_value={"status":"Active"})),patch.object(c,"registration_block_reason",AsyncMock(return_value=None)) as reason:
            bot.get_chat_member.return_value=S(status="restricted",is_member=True,can_send_messages=True)
            self.assertTrue(await c._active(17,ctx))
            reason.assert_awaited_once()
            bot.get_chat_member.return_value=S(status="restricted",is_member=True,can_send_messages=False)
            self.assertFalse(await c._active(17,ctx))
            bot.get_chat_member.return_value=S(status="left")
            self.assertFalse(await c._active(17,ctx))
            bot.get_chat_member.side_effect=RuntimeError
            self.assertFalse(await c._active(17,ctx))

    async def test_document_upload_single_scoped_job(self):
        ctx=app_context({"ui_panel_msg_id":9,"ui_panel_chat_id":17})
        q=S(message=S(chat_id=17,message_id=9),from_user=S(id=17))
        document=S(mime_type="image/png",file_name="photo.png",file_size=100,file_id="original")
        msg=S(chat_id=17,photo=[],document=document,media_group_id=None,reply_text=AsyncMock())
        upd=S(message=msg,effective_user=S(id=17),effective_chat=S(type="private",id=17))
        with patch.object(c,"available",return_value=True),patch.object(c,"_active",AsyncMock(return_value=True)),patch.object(c,"_download",AsyncMock(return_value=b"image")) as download,patch.object(c,"_send_art",AsyncMock()) as send,patch.object(c,"edit_tracked_panel",AsyncMock()):
            await c.action(q,ctx,"mem:christmas:upload_full:frame")
            flow=ctx.user_data["mem_awaiting"]
            self.assertTrue(await c.handle_upload(upd,ctx,flow))
            self.assertNotIn("mem_awaiting",ctx.user_data)
            await asyncio.gather(*ctx.tasks)
            download.assert_awaited_once_with(ctx.bot,"original",100)
            send.assert_awaited_once_with(ctx,17,17,"frame",b"image",mode="fit")

    def test_bad_documents_rejected(self):
        for mime,name in [("application/pdf","file.png"),("video/mp4","x.mp4"),("image/gif","x.gif")]:
            with self.assertRaises(ValueError):
                c._upload_media(S(photo=[],document=S(mime_type=mime,file_name=name)))
        with self.assertRaises(ValueError):
            c._upload_media(S(photo=[S()],media_group_id="album"))

    async def test_rate_limit_and_bounded_workers(self):
        one,two,three=[app_context() for i in range(3)]
        gate=asyncio.Event()
        async def loader():
            await gate.wait()
            return b"image"
        with patch.object(c,"_active",AsyncMock(return_value=True)),patch.object(c,"_send_art",AsyncMock()):
            try:
                await c._enqueue(one,1,1,"frame",loader)
                await c._enqueue(two,2,2,"frame",loader)
                with self.assertRaisesRegex(ValueError,"sebelumnya"):
                    await c._enqueue(one,1,1,"frame",loader)
                with self.assertRaisesRegex(ValueError,"penuh"):
                    await c._enqueue(three,3,3,"frame",loader)
            finally:
                gate.set()
                await asyncio.gather(*one.tasks,*two.tasks)
            with self.assertRaisesRegex(ValueError,"8 detik"):
                await c._enqueue(one,1,1,"frame",loader)
            self.assertFalse(c._busy_users)

    async def test_directory_search_page_zero_back_and_details(self):
        rows=[{"id":i,"display_name":f"Member {i}","member_code":f"RTH-{i:04}","username":None,"role_name":"Member"} for i in range(7)]
        conn=S(fetch=AsyncMock(return_value=rows),fetchrow=AsyncMock(return_value=rows[0]))
        text,kb=await m._directory(conn,6,"Member","search")
        self.assertIn("mem:list:search:0",str(kb))
        self.assertIn("mem:member:0:search:6",str(kb))
        self.assertEqual(conn.fetch.await_args.args[-2:],("%Member%",6))
        text,kb=await m._directory_profile(conn,0,"search",6)
        self.assertIn("RTH-0000",text)
        self.assertIn("mem:list:search:6",str(kb))
        self.assertNotIn("telegram_id",text)

    def test_help_search_and_unsent_unconfigured(self):
        with patch.object(m,"unsent_enabled",return_value=False):
            _,kb=m._help_search("kartu")
            self.assertIn("mem:card",str(kb))
            _,kb=m._help_search("menfess")
            self.assertNotIn("mf:home",str(kb))
