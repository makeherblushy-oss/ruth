"""Offline unit coverage for Unsent and Premium V1.1."""
import unittest
from dataclasses import replace
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
from datetime import datetime, timezone
from PIL import Image
from test_ruthless import Conn
from bot import database as db
from bot.handlers import menfess as mf, dashboard
from bot.utils.card_generator import generate_member_card

class FakeBot:
    def __init__(self,missing=None,bot_right=True):
        self.missing=missing;self.bot_right=bot_right
        self.send_message=AsyncMock(return_value=S(message_id=12))
        self.send_photo=AsyncMock(return_value=S(message_id=13))
        self.send_audio=AsyncMock(return_value=S(message_id=14))
        self.edit_message_caption=AsyncMock()
    async def get_chat(self,ref):
        i={"@maincircle":-10012345,"@unsentcircle":-10023456}.get(ref,ref)
        return S(id=i,type="supergroup" if i==-100 else "channel",username="example_"+str(abs(i)))
    async def get_me(self):return S(id=99,username="ruthfixturebot")
    async def get_chat_member(self,chat,uid):
        if uid==99:return S(status="administrator" if self.bot_right else "member",can_post_messages=self.bot_right)
        return S(status="left" if self.missing==chat else "member")

class TestUnsent(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.old=db.POOL
        self.conf=replace(mf.settings,main_channel_id="@maincircle",menfess_channel_id="@unsentcircle")
        db.POOL=S(acquire=lambda:Conn())
    async def asyncTearDown(self):db.POOL=self.old

    async def test_gate_requires_all_three(self):
        with patch.object(mf,"settings",self.conf),patch.object(mf,"get_member_record",AsyncMock(return_value={"status":"Active"})):
            for missing in [-100,-10012345,-10023456]:
                bot=FakeBot(missing)
                chat,error,links=await mf.gate(bot,2)
                self.assertIsNone(chat);self.assertIn("Lengkapi",error)
                buttons=[b.text for row in links for b in row]
                self.assertTrue(any("Channel utama" in b for b in buttons))
                self.assertTrue(any("Channel Unsent" in b for b in buttons))
            chat,error,links=await mf.gate(FakeBot(),2)
            self.assertEqual(chat.id,-10023456);self.assertIsNone(error)
            self.assertEqual(len(links[0]),2)
            msg,kb=mf.home_panel(chat,links)
            self.assertNotIn("terverifikasi",msg)
            self.assertFalse(any(b.url for row in kb.inline_keyboard for b in row))

    async def test_one_channel_inaccessible_keeps_other_check_and_links(self):
        from telegram.error import BadRequest
        class Inaccessible(FakeBot):
            async def get_chat(self,ref):
                if ref=="@maincircle":raise BadRequest("chat not found")
                return await super().get_chat(ref)
        with patch.object(mf,"settings",self.conf),patch.object(mf,"get_member_record",AsyncMock(return_value={"status":"Active"})):
            chat,error,links=await mf.gate(Inaccessible(),2)
            self.assertIsNone(chat)
            self.assertIn("Channel utama: Belum bisa dicek",error)
            self.assertIn("Channel Unsent: Terverifikasi",error)
            self.assertEqual(len(links[0]),2)

    async def test_gate_disabled_unregistered_or_admin_missing(self):
        with patch.object(mf,"settings",self.conf),patch.object(mf,"get_member_record",AsyncMock(return_value={"status":"Active"})):
            self.assertIsNotNone((await mf.gate(FakeBot(bot_right=False),2))[1])
        with patch.object(mf,"settings",self.conf),patch.object(mf,"get_member_record",AsyncMock(return_value={"status":"Restricted"})):
            self.assertIsNotNone((await mf.gate(FakeBot(),2))[1])
        with patch.object(mf,"settings",replace(self.conf,menfess_channel_id="")),patch.object(mf,"get_member_record",AsyncMock(return_value={"status":"Active"})):
            self.assertIn("belum dibuka",(await mf.gate(FakeBot(),2))[1])
        with patch.object(mf,"settings",replace(self.conf,menfess_channel_id="@maincircle")),patch.object(mf,"get_member_record",AsyncMock(return_value={"status":"Active"})):
            self.assertIn("belum valid",(await mf.gate(FakeBot(),2))[1])

    async def test_html_and_music_url(self):
        d={"category":"someone","body":"<b>hey & you</b>"}
        self.assertIn("&lt;b&gt;hey &amp; you",mf.post_text(d,7))
        for bad in ("http://open.spotify.com/track/x","https://open.spotify.com.evil.test/x","https://open.spotify.com@evil.test/x","javascript:alert(1)","https://www.youtube.com:17/watch?v=x"):
            self.assertIsNone(mf.music_url(bad))
        self.assertIsNotNone(mf.music_url("https://open.spotify.com/track/example"))

    async def test_card_actual_dimensions(self):
        image=Image.open(generate_member_card({"member_code":"RTH-0012","display_name":"A long IC name with multiple words to check fit","role_name":"Member","joined_at":datetime.now(timezone.utc)}))
        self.assertEqual(image.size,(1080,620))

    async def test_staff_priority(self):
        con=S(fetchval=AsyncMock(side_effect=[2,1,3]))
        text,kb=await dashboard.home_panel(con,{"display_name":"Ken"})
        self.assertIn("2 laporan",text)
        self.assertEqual(kb.inline_keyboard[0][0].callback_data,"dash:reports")

class TestPublication(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.old=db.POOL
        self.conf=replace(mf.settings,main_channel_id="@maincircle",menfess_channel_id="@unsentcircle")
        class Store(Conn):
            async def fetch(self,q,*args):return []
            async def fetchrow(self,q,*args):
                if "verification_sessions" in q:return None
                return {"id":24,"status":"sent"} if getattr(self,"reserved",False) else None
            async def fetchval(self,q,*args):
                if "RETURNING id" in q:
                    self.reserved=True;return 24
                return 0
        self.store=Store();db.POOL=self.store
        self.bot=FakeBot()
        self.ch=S(id=-10023456)
        self.d={"key":"fixture-draft","category":"random","body":"<hello>","photo":"photo-file",
                "song":"https://open.spotify.com/track/example","audio":None}
        self.patch1=patch.object(mf,"settings",self.conf);self.patch1.start()
        self.patch2=patch.object(mf,"get_member_record",AsyncMock(return_value={"status":"Active"}));self.patch2.start()
    async def asyncTearDown(self):
        self.patch2.stop();self.patch1.stop();db.POOL=self.old

    async def test_publish_photo_link_and_duplicate(self):
        res=await mf.publish(self.bot,777,self.d,self.ch)
        self.assertIn("Menfess terbit",res)
        self.bot.send_photo.assert_awaited_once()
        args,kw=self.bot.send_photo.await_args
        self.assertEqual(args[0],self.ch.id)
        self.assertIn("&lt;hello&gt;",kw["caption"])
        self.assertNotIn("777",kw["caption"])
        self.assertEqual(kw["reply_markup"].inline_keyboard[0][0].url,self.d["song"])
        again=await mf.publish(self.bot,777,self.d,self.ch)
        self.assertIn("sudah diproses",again)
        self.bot.send_photo.assert_awaited_once()
        self.assertTrue(any("pg_advisory_xact_lock" in q for q,a in self.store.queries))

    async def test_subscriber_leaves_after_preview(self):
        self.bot.missing=-10023456
        result=await mf.publish(self.bot,777,self.d,self.ch)
        self.assertIn("Lengkapi",result)
        self.bot.send_photo.assert_not_awaited()
        self.assertFalse(getattr(self.store,"reserved",False))

    async def test_partial_audio_delivery_does_not_repost(self):
        from io import BytesIO
        from telegram.error import BadRequest
        self.bot.send_audio.side_effect=BadRequest("fixture")
        with patch.object(mf,"prepare_audio",AsyncMock(return_value=BytesIO(b"fixture"))):
            result=await mf.publish(self.bot,777,{**self.d,"song":None,"audio":"audio"},self.ch)
        self.assertIn("soundtrack tambahan gagal",result)
        # The primary is always readable; rejected audio must not require
        # another successful edit before the text becomes visible.
        self.bot.edit_message_caption.assert_not_awaited()
        self.assertIn("Send yours via",self.bot.send_photo.await_args.kwargs["caption"])
        self.assertTrue(any("partial" in a for q,a in self.store.queries))
        self.bot.send_photo.assert_awaited_once()

    async def test_ambiguous_telegram_error_is_not_success(self):
        from telegram.error import TimedOut
        self.bot.send_photo.side_effect=TimedOut()
        result=await mf.publish(self.bot,777,self.d,self.ch)
        self.assertIn("belum bisa dipastikan",result)
        self.assertTrue(any("uncertain" in a for q,a in self.store.queries))
        await mf.publish(self.bot,777,self.d,self.ch)
        self.bot.send_photo.assert_awaited_once()

    async def test_registered_handlers(self):
        import main,os
        from telegram.ext import Application, CommandHandler, CallbackQueryHandler
        captured=[]
        with patch.dict(os.environ,{key:"" for key in ("HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","http_proxy","https_proxy","all_proxy")}),patch.object(Application,"run_polling",lambda app,**kwargs: captured.append(app)):
            main.main()
        app=captured[0]
        self.assertTrue(any(isinstance(h,CommandHandler) and "menfess" in h.commands for h in app.handlers[0]))
        self.assertTrue(any(isinstance(h,CallbackQueryHandler) and h.pattern.pattern=="^mf:" for h in app.handlers[0]))
        await app.bot.shutdown()

    async def test_photo_contains_all_corners(self):
        import io
        from PIL import ImageDraw,ImageOps,ImageEnhance
        for w,h in ((960,400),(600,600),(400,960)):
            source=Image.new("RGB",(w,h),(150,150,150))
            d=ImageDraw.Draw(source)
            # Brightness-coded corners detect crop or fade on foreground.
            for x,y,tone in ((0,0,240),(w//2,0,185),(0,h//2,90),(w//2,h//2,35)):
                d.rectangle((x,y,x+w//2-1,y+h//2-1),fill=(tone,)*3)
            b=io.BytesIO();source.save(b,"PNG")
            card=Image.open(generate_member_card({"member_code":"RTH-0024","display_name":"Fixture"},b.getvalue()))
            expected=ImageOps.contain(ImageEnhance.Contrast(ImageOps.grayscale(source).convert("RGB")).enhance(1.05),(472,472),method=Image.Resampling.LANCZOS)
            x=608+(472-expected.width)//2;y=(620-expected.height)//2
            actual=card.crop((x,y,x+expected.width,y+expected.height))
            inner=(23,17,expected.width-17,expected.height-17)
            self.assertEqual(actual.crop(inner).tobytes(),expected.crop(inner).tobytes())
            for ax,ay in ((0,0),(expected.width-1,0),(0,expected.height-1),(expected.width-1,expected.height-1)):
                self.assertGreaterEqual(actual.getpixel((ax,ay))[0],int(expected.getpixel((ax,ay))[0]*.77))
            if w==h:self.assertEqual(actual.size,(472,472))

    async def test_to_someone_recipient_only_and_changed_rejected(self):
        target={"id":888,"username":"membertarget"}
        d={**self.d,"category":"someone","recipient":target}
        with patch.object(mf,"resolve_recipient",AsyncMock(return_value={"id":999,"username":"membertarget"})):
            result=await mf.publish(self.bot,777,d,self.ch)
            self.assertIn("Penerima tidak valid",result)
            self.bot.send_photo.assert_not_awaited()
        with patch.object(mf,"resolve_recipient",AsyncMock(return_value=target)):
            result=await mf.publish(self.bot,777,d,self.ch)
            self.assertIn("Menfess terbit",result)
        caption=self.bot.send_photo.await_args.kwargs["caption"]
        self.assertIn("To:",caption)
        self.assertIn("@membertarget",caption)
        self.assertNotIn("777",caption)
        self.assertNotIn("888",caption)
        self.assertNotIn("MF-",caption)
        self.assertNotIn("#TO_SOMEONE",caption)
        self.assertIn("Send yours via",caption)

    async def test_to_someone_without_recipient_never_publishes(self):
        result=await mf.publish(self.bot,777,{**self.d,"category":"someone","recipient":None},self.ch)
        self.assertIn("Penerima tidak valid",result)
        self.bot.send_photo.assert_not_awaited()
        self.assertFalse(getattr(self.store,"reserved",False))

    async def test_audio_only_no_public_code(self):
        from io import BytesIO
        with patch.object(mf,"prepare_audio",AsyncMock(return_value=BytesIO(b"fixture"))):
            result=await mf.publish(self.bot,777,{**self.d,"photo":None,"audio":"fixture","song":None},self.ch)
        self.assertIn("Menfess terbit",result)
        kw=self.bot.send_audio.await_args.kwargs
        self.assertEqual(kw["title"],"Soundtrack")
        self.assertNotIn("MF-",kw["caption"])
        self.assertIn("Send yours via",kw["caption"])

    async def test_post_reference_links(self):
        self.assertEqual(mf.post_reference("https://t.me/ruthunsent/123"),("@ruthunsent",123))
        self.assertEqual(mf.post_reference("https://t.me/c/1234567890/12"),(-1001234567890,12))
        self.assertEqual(mf.post_reference("https://t.me/s/ruthunsent/123"),("@ruthunsent",123))
        self.assertIsNone(mf.post_reference("https://evil.example/ruthunsent/12"))
        self.assertIsNone(mf.post_reference("https://t.me.evil.example/ruthunsent/12"))
        for category in ("random","thanks","night"):
            body=mf.post_text({"category":category,"body":"Sample"},24,"ruthfixturebot")
            self.assertNotIn("MF-",body)
            self.assertNotIn("#",body)
            self.assertIn("?start=unsent",body)

    async def test_photo_audio_text_order(self):
        from io import BytesIO
        with patch.object(mf,"prepare_audio",AsyncMock(return_value=BytesIO(b"fixture"))):
            result=await mf.publish(self.bot,777,{**self.d,"audio":"fixture","song":None},self.ch)
        self.assertIn("Menfess terbit",result)
        self.bot.send_photo.assert_awaited_once()
        self.assertEqual(self.bot.send_photo.await_args.args,(self.ch.id,self.d["photo"]))
        self.assertIn("&lt;hello&gt;",self.bot.send_photo.await_args.kwargs["caption"])
        self.bot.edit_message_caption.assert_awaited_once()
        self.assertEqual(self.bot.edit_message_caption.await_args.kwargs["caption"],"")
        self.assertEqual(self.bot.edit_message_caption.await_args.kwargs["message_id"],13)
        kw=self.bot.send_audio.await_args.kwargs
        self.assertEqual(kw["reply_to_message_id"],13)
        self.assertIn("&lt;hello&gt;",kw["caption"])
        self.assertIn("Send yours via",kw["caption"])
        self.assertEqual(kw["title"],"Soundtrack")
        self.assertIsNotNone(kw["reply_markup"])
