"""Independent regression coverage for Unsent's safe partial delivery and UX."""
import io
import unittest
from dataclasses import replace
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,patch

from telegram.error import TimedOut
from test_ruthless import Conn
from test_unsent import FakeBot
from bot import database as db
from bot.handlers import menfess as mf


class DeliveryStore(Conn):
    async def fetch(self,q,*args):
        return []
    async def fetchrow(self,q,*args):
        if "verification_sessions" in q:return None
        return {"id":71,"status":"sending"} if getattr(self,"reserved",False) else None
    async def fetchval(self,q,*args):
        if "RETURNING id" in q:
            self.reserved=True
            return 71
        return 0


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db=DeliveryStore()
        self.patches=[
            patch.object(db,"POOL",self.db),
            patch.object(mf,"gate",AsyncMock(return_value=(S(id=-10023456),None,[]))),
            patch.object(mf,"prepare_audio",AsyncMock(side_effect=lambda *_:io.BytesIO(b"fixture"))),
            patch.object(mf,"blocked_word",AsyncMock(return_value=False)),
        ]
        for p in self.patches:p.start()
        self.bot=FakeBot()
        self.d={"key":"regression","category":"random","body":"A little hello",
                "photo":"p","audio":"a","song":None}
        self.ch=S(id=-10023456)

    async def asyncTearDown(self):
        for p in reversed(self.patches):p.stop()

    async def test_ambiguous_audio_keeps_primary_caption_without_reposting(self):
        self.bot.send_audio.side_effect=TimedOut()
        out=await mf.publish(self.bot,777,self.d,self.ch)
        self.assertIn("belum bisa dipastikan",out)
        self.assertIn("A little hello",self.bot.send_photo.await_args.kwargs["caption"])
        self.assertNotIn("MF-",self.bot.send_photo.await_args.kwargs["caption"])
        self.bot.edit_message_caption.assert_not_awaited()
        self.assertTrue(any("uncertain" in args and 13 in args for q,args in self.db.queries))
        out=await mf.publish(self.bot,777,self.d,self.ch)
        self.assertIn("sudah diproses",out)
        self.bot.send_photo.assert_awaited_once()
        self.bot.send_audio.assert_awaited_once()

    async def test_checkpoint_failure_stops_secondary_send(self):
        original=mf.save_delivery
        saves=[]
        async def save(*args,**kwargs):
            saves.append((args,kwargs))
            if len(saves)==1:raise RuntimeError("database temporarily down")
            return await original(*args,**kwargs)
        with patch.object(mf,"save_delivery",side_effect=save):
            out=await mf.publish(self.bot,777,self.d,self.ch)
        self.assertIn("belum bisa dipastikan",out)
        self.bot.send_photo.assert_awaited_once()
        self.bot.send_audio.assert_not_awaited()
        self.bot.edit_message_caption.assert_not_awaited()
        self.assertIn("A little hello",self.bot.send_photo.await_args.kwargs["caption"])
        self.assertEqual(saves[1][0][1:3],("uncertain",13))

    async def test_cosmetic_cleanup_failure_does_not_mark_send_failed(self):
        self.bot.edit_message_caption.side_effect=TimedOut()
        out=await mf.publish(self.bot,777,self.d,self.ch)
        self.assertIn("Menfess terbit",out)
        self.assertIn("Teks cadangan",out)
        self.assertTrue(any("sent" in args and 13 in args and 14 in args for q,args in self.db.queries))
        self.bot.send_audio.assert_awaited_once()
        self.bot.send_photo.assert_awaited_once()


class HistoryDraftTests(unittest.IsolatedAsyncioTestCase):
    async def test_history_is_own_only_even_without_membership_gate(self):
        class Store(Conn):
            async def fetch(self,q,*args):
                self.queries.append((q,args))
                return [{"id":42,"status":"uncertain","category":"someone","channel_id":-10023456,
                         "message_id":13,"audio_message_id":14}]
        store=Store()
        ctx=S(user_data={},bot=S())
        q=S(message=S(chat_id=777),from_user=S(id=777),data="mf:history",answer=AsyncMock())
        with patch.object(db,"POOL",store),patch.object(mf,"valid_panel",return_value=True),patch.object(mf,"gate",AsyncMock()) as gate,patch.object(mf,"smart_render",AsyncMock()) as render:
            await mf.callback(S(callback_query=q),ctx)
        gate.assert_not_awaited()
        self.assertIn("WHERE telegram_id=$1",store.queries[0][0])
        self.assertEqual(store.queries[0][1],(777,))
        self.assertIn("Jangan kirim ulang",render.await_args.args[2])
        self.assertEqual(render.await_args.args[3].inline_keyboard[0][1].url,"https://t.me/c/23456/14")

    async def test_expired_pending_input_explains_loss(self):
        ctx=S(user_data={"ui_panel_msg_id":22,"ui_panel_chat_id":777},bot=S())
        d=mf.fresh(ctx);d.update(input="body",panel=22,expires=0)
        msg=S(chat_id=777,reply_text=AsyncMock())
        update=S(message=msg,effective_chat=S(type="private"))
        self.assertTrue(await mf.handle_input(update,ctx))
        self.assertIn("15 menit",msg.reply_text.await_args.args[0])
        self.assertNotIn(mf.KEY,ctx.user_data)

    async def test_replacing_draft_requires_confirmation(self):
        ctx=S(user_data={},bot=S())
        d=mf.fresh(ctx);d["body"]="Do not discard me"
        q=S(message=S(chat_id=777),from_user=S(id=777),data="mf:new",answer=AsyncMock())
        with patch.object(mf,"valid_panel",return_value=True),patch.object(mf,"gate",AsyncMock(return_value=(S(id=-10023456),None,[]))),patch.object(mf,"smart_render",AsyncMock()) as render:
            await mf.callback(S(callback_query=q),ctx)
            self.assertEqual(ctx.user_data[mf.KEY]["body"],"Do not discard me")
            self.assertEqual(render.await_args.args[3].inline_keyboard[0][0].callback_data,"mf:new_confirm")
            q.data="mf:new_confirm"
            await mf.callback(S(callback_query=q),ctx)
            self.assertNotEqual(ctx.user_data[mf.KEY]["key"],d["key"])

    async def test_combined_preview_has_both_media_and_confirmation_only_on_audio(self):
        bot=FakeBot()
        bot.delete_message=AsyncMock()
        events=[]
        async def photo(*args,**kwargs):
            events.append("photo")
            return S(message_id=31,chat_id=777)
        async def audio(*args,**kwargs):
            events.append("audio")
            return S(message_id=32,chat_id=777)
        bot.send_photo.side_effect=photo;bot.send_audio.side_effect=audio
        ctx=S(user_data={},bot=bot)
        d=mf.fresh(ctx);d.update(body="Hey",photo="p",audio="a")
        q=S(message=S(chat_id=777,message_id=30,delete=AsyncMock()),from_user=S(id=777),data="mf:preview",answer=AsyncMock())
        with patch.object(mf,"valid_panel",return_value=True),patch.object(mf,"gate",AsyncMock(return_value=(S(id=-10023456),None,[]))),patch.object(mf,"prepare_audio",AsyncMock(return_value=io.BytesIO(b"fixture"))):
            await mf.callback(S(callback_query=q),ctx)
        self.assertEqual(events,["photo","audio"])
        self.assertTrue(d["previewed"])
        self.assertEqual(ctx.user_data["ui_panel_msg_id"],32)
        self.assertEqual(ctx.user_data["unsent_preview_photo"],(777,31))
        self.assertNotIn("reply_markup",bot.send_photo.await_args.kwargs)
        self.assertIn("Hey",bot.send_audio.await_args.kwargs["caption"])
        self.assertEqual(bot.send_audio.await_args.kwargs["reply_to_message_id"],31)
        self.assertEqual(bot.send_audio.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data,
                         f"mf:send:{d['key']}")
        await mf.clear_preview(ctx,777)
        bot.delete_message.assert_awaited_once_with(chat_id=777,message_id=31)


class SharedFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_filter_obeys_toggle_level_and_token_match(self):
        class Store(Conn):
            enabled="on";min_level="3"
            async def fetchval(self,q,*args):
                if args[0]=="filter_enabled":return self.enabled
                if args[0]=="filter_min_level":return self.min_level
                return None
            async def fetch(self,q,*args):
                self.queries.append((q,args))
                return [r for r in [{"word":"bad","level":3},{"word":"mild","level":1}] if r["level"]>=args[0]]
        store=Store()
        with patch.object(db,"POOL",store):
            self.assertFalse(await mf.blocked_word("badminton"))
            self.assertTrue(await mf.blocked_word("BAD!"))
            self.assertFalse(await mf.blocked_word("mild"))
            store.min_level="1"
            self.assertTrue(await mf.blocked_word("mild"))
            store.enabled="off"
            self.assertFalse(await mf.blocked_word("BAD!"))
