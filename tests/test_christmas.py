import io
import asyncio
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch

for key, value in {"BOT_TOKEN":"123:offline-fixture", "DATABASE_URL":"postgresql://offline",
                   "OWNER_ID":"1", "MAIN_GROUP_ID":"-100", "LOG_GROUP_ID":"-200",
                   "ALLOWED_GROUP_IDS":"-100,-200", "TIMEZONE":"Asia/Jakarta"}.items():
    os.environ.setdefault(key,value)

from PIL import Image
from telegram.ext import ApplicationHandlerStop, Application, CommandHandler
from bot.handlers import christmas as c, member_callbacks as m
from bot.utils.panel_flow import flow_valid
import main


def png(size,color,mode="RGB"):
    out=io.BytesIO()
    Image.new(mode,size,color).save(out,"PNG")
    return out.getvalue()


def app_context(user_data=None):
    tasks=[]
    def create_task(coro):
        task=asyncio.create_task(coro)
        tasks.append(task)
        return task
    return S(user_data=user_data or {},bot=S(send_message=AsyncMock()),application=S(create_task=create_task),tasks=tasks)


class ChristmasTest(unittest.IsolatedAsyncioTestCase):
    def test_hub_only_during_event(self):
        self.assertFalse(c.seasonal(date(2026,12,23)))
        self.assertTrue(c.seasonal(date(2026,12,24)))
        self.assertTrue(c.seasonal(date(2026,12,25)))
        self.assertFalse(c.seasonal(date(2026,12,26)))
        with patch.object(c,"today",return_value=date(2026,12,24)):
            self.assertIn("Join Christmas",str(m.member_home_keyboard({"status":"Active"})))
            self.assertNotIn("mem:christmas",str(m.member_home_keyboard({"status":"Muted"})))
        with patch.object(c,"today",return_value=date(2026,12,26)):
            self.assertNotIn("mem:christmas",str(m.member_home_keyboard({"status":"Active"})))
            self.assertTrue(c.available())

    def test_entrypoint_registers_command(self):
        env={key:value for key,value in os.environ.items() if not key.lower().endswith("_proxy")}
        with patch.dict(os.environ,env,clear=True),patch.object(Application,"run_polling",autospec=True) as run:
            main.main()
            app=run.call_args.args[0]
            self.assertTrue(any(isinstance(h,CommandHandler) and "christmas" in h.commands for h in app.handlers[0]))

    def test_composition_no_crop_and_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"frame.png"
            overlay=Image.new("RGBA",(200,200),"#254235")
            overlay.paste((0,0,0,0),(20,20,180,180))
            overlay.save(path)
            data=png((120,60),"#aabbcc")
            rendered=Image.open(io.BytesIO(c.compose(data,path)))
            self.assertEqual(rendered.size,(200,200))
            self.assertEqual(rendered.getpixel((0,0)),(37,66,53))
            self.assertEqual(rendered.getpixel((100,100)),(170,187,204))
            self.assertNotEqual(rendered.getpixel((100,22)),(170,187,204))
            filled=Image.open(io.BytesIO(c.compose(data,path,"cover")))
            self.assertEqual(filled.getpixel((100,22)),(170,187,204))
            with self.assertRaises(ValueError):
                c.compose(b"not image",path)
            with self.assertRaises(ValueError):
                c.compose(data+b"x"*c.MAX_BYTES,path)
            with self.assertRaises(ValueError):
                c.compose(png((1,1),"white"),path)

    async def test_command_private_active_only(self):
        msg=S(reply_text=AsyncMock(return_value=S(message_id=4,chat_id=17)))
        ctx=S(user_data={"mem_awaiting":{"kind":"old"},"unsent_draft":{"input":"body","body":"keep"}})
        update=S(message=msg,effective_chat=S(type="group"),effective_user=S(id=17))
        with patch.object(c,"available",return_value=True),patch.object(c,"_active",AsyncMock(return_value=True)) as active:
            await c.cmd(update,ctx)
            active.assert_not_awaited()
            update.effective_chat.type="private"
            await c.cmd(update,ctx)
            self.assertEqual(ctx.user_data["ui_panel_msg_id"],4)
            self.assertEqual(ctx.user_data["unsent_draft"],{"body":"keep"})
            self.assertNotIn("mem_awaiting",ctx.user_data)
        with patch.object(c,"available",return_value=True),patch.object(c,"_active",AsyncMock(return_value=False)):
            await c.cmd(update,ctx)
            self.assertIn("belum aktif",msg.reply_text.await_args.args[0])

    async def test_event_profile_uses_telegram_not_ic(self):
        ctx=app_context()
        q=S(message=S(chat_id=17,message_id=9),from_user=S(id=17))
        with patch.object(c,"available",return_value=True),patch.object(c,"_active",AsyncMock(return_value=True)),patch.object(c,"_telegram_photo",AsyncMock(return_value=b"image")) as profile,patch.object(c,"_own_photo",AsyncMock()) as ic,patch.object(c,"_send_art",AsyncMock()) as send:
            text,kb=await c.action(q,ctx,"mem:christmas:telegram:frame")
            await asyncio.gather(*ctx.tasks)
            profile.assert_awaited_once_with(ctx,17)
            ic.assert_not_awaited()
            send.assert_awaited_once_with(ctx,17,17,"frame",b"image",mode="fit")
            self.assertIn("Pakai PP Telegram",str(kb))
            self.assertIn("Kirim foto",str(kb))

    async def test_routed_upload_once_and_no_profile_write(self):
        ctx=app_context({"ui_panel_msg_id":9,"ui_panel_chat_id":17})
        q=S(message=S(chat_id=17,message_id=9),from_user=S(id=17))
        with patch.object(c,"available",return_value=True),patch.object(c,"_active",AsyncMock(return_value=True)):
            await c.action(q,ctx,"mem:christmas:upload:frame")
            flow=flow_valid(ctx,"mem_awaiting",17)
            self.assertEqual(flow["kind"],"christmas_photo")
            msg=S(chat_id=17,photo=[S(file_id="temp",file_size=100)],media_group_id=None,text=None)
            upd=S(message=msg,effective_chat=S(type="private",id=17),effective_user=S(id=17))
            with patch.object(main.menfess,"handle_input",AsyncMock(return_value=False)),patch.object(m,"get_member_record",AsyncMock(return_value={"status":"Active"})),patch.object(c,"_download",AsyncMock(return_value=b"image")),patch.object(c,"_send_art",AsyncMock()) as send,patch.object(c,"edit_tracked_panel",AsyncMock()):
                with self.assertRaises(ApplicationHandlerStop):
                    await main.route_interactive_text_inputs(upd,ctx)
                self.assertNotIn("mem_awaiting",ctx.user_data)
                await asyncio.gather(*ctx.tasks)
                send.assert_awaited_once_with(ctx,17,17,"frame",b"image",mode="cover")
                self.assertNotIn("mem_awaiting",ctx.user_data)
                await main.route_interactive_text_inputs(upd,ctx)
                self.assertEqual(send.await_count,1)

    async def test_stale_upload_and_cancel(self):
        ctx=S(user_data={"ui_panel_msg_id":8,"ui_panel_chat_id":17,"mem_awaiting":{"kind":"christmas_photo","panel":9,"format":"frame"}})
        with patch.object(c,"available",return_value=True):
            self.assertFalse(await c.handle_upload(S(message=S(chat_id=17)),ctx,ctx.user_data["mem_awaiting"]))
        self.assertNotIn("mem_awaiting",ctx.user_data)
        ctx.user_data["mem_awaiting"]={"kind":"christmas_photo"}
        await c.cancel_upload_on_command(None,ctx)
        self.assertNotIn("mem_awaiting",ctx.user_data)

    async def test_send_requires_active_and_limit(self):
        bot=S(get_file=AsyncMock(),send_document=AsyncMock())
        with self.assertRaises(ValueError):
            await c._download(bot,"too-large",c.MAX_BYTES+1)
        bot.get_file.assert_not_awaited()
        with patch.object(c,"_active",AsyncMock(return_value=False)):
            with self.assertRaises(PermissionError):
                await c._send_art(S(bot=bot),17,17,"frame",b"image")
        bot.send_document.assert_not_awaited()
