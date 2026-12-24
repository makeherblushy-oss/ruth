"""Seasonal Unsent draws on the existing anonymous pipeline, not a separate publisher."""
import io
from datetime import date
from types import SimpleNamespace as S
import unittest
from unittest.mock import AsyncMock,patch

from test_ruthless import Conn
from test_unsent import FakeBot
from bot import database as db
from bot.handlers import menfess as mf, member, christmas


class SeasonalTests(unittest.IsolatedAsyncioTestCase):
    def test_dates_and_public_layout(self):
        self.assertFalse(christmas.seasonal(date(2026,12,23)))
        self.assertTrue(christmas.seasonal(date(2026,12,24)))
        self.assertTrue(christmas.seasonal(date(2026,12,25)))
        self.assertFalse(christmas.seasonal(date(2026,12,26)))
        text=mf.post_text({"category":"christmas_someone","recipient":{"id":333,"username":"memberrp"},"body":"Hey & merry"},71,"ruthfixturebot")
        self.assertIn("CHRISTMAS / UNSENT",text)
        self.assertIn("@memberrp",text)
        self.assertIn("Hey &amp; merry",text)
        self.assertIn("start=unsent_christmas",text)
        self.assertNotIn("MF-",text)
        self.assertNotIn("333",text)
        general=mf.post_text({"category":"christmas","body":"Merry Christmas"},None,"ruthfixturebot")
        self.assertNotIn("Untuk:",general)
        self.assertNotIn("CHRISTMAS",mf.post_text({"category":"random","body":"Hello"},None,"ruthfixturebot"))

    def context(self,data="mf:christmas"):
        return (S(user_data={},bot=S()),
                S(message=S(chat_id=777,message_id=42),from_user=S(id=777),data=data,answer=AsyncMock()))

    async def test_enter_gate_and_preserve_draft(self):
        ctx,q=self.context()
        old=mf.fresh(ctx);old["body"]="Don't lose this"
        with patch.object(mf,"seasonal",return_value=True),patch.object(mf,"valid_panel",return_value=True),patch.object(mf,"gate",AsyncMock(return_value=(S(id=-10023456),None,[]))) as gate,patch.object(mf,"smart_render",AsyncMock()) as render:
            await mf.callback(S(callback_query=q),ctx)
            gate.assert_awaited_once_with(ctx.bot,777)
            self.assertIs(ctx.user_data[mf.KEY],old)
            self.assertIn("CHRISTMAS UNSENT",render.await_args.args[2])
            q.data="mf:christmas_new"
            await mf.callback(S(callback_query=q),ctx)
            self.assertEqual(ctx.user_data[mf.KEY]["body"],"Don't lose this")
            self.assertEqual(render.await_args.args[3].inline_keyboard[0][0].callback_data,"mf:christmas_new_confirm")
            q.data="mf:christmas_new_confirm"
            await mf.callback(S(callback_query=q),ctx)
            self.assertEqual(ctx.user_data[mf.KEY]["category"],"christmas")

    async def test_blocked_gate_preserves_seasonal_retry(self):
        ctx,q=self.context()
        with patch.object(mf,"seasonal",return_value=True),patch.object(mf,"valid_panel",return_value=True),patch.object(mf,"gate",AsyncMock(return_value=(None,"Lengkapi akses",[]))),patch.object(mf,"smart_render",AsyncMock()) as render:
            await mf.callback(S(callback_query=q),ctx)
        self.assertNotIn(mf.KEY,ctx.user_data)
        self.assertIn("mf:christmas",{b.callback_data for row in render.await_args.args[3].inline_keyboard for b in row})

    async def test_expired_link_and_conversion_are_explicit(self):
        ctx,q=self.context("mf:christmas_new_confirm")
        d=mf.fresh(ctx,True);d.update(body="Keep this",category="christmas_someone",recipient={"id":444,"username":"rp"},photo="file")
        with patch.object(mf,"seasonal",return_value=False),patch.object(mf,"valid_panel",return_value=True),patch.object(mf,"gate",AsyncMock(return_value=(S(id=-10023456),None,[]))),patch.object(mf,"smart_render",AsyncMock()) as render:
            await mf.callback(S(callback_query=q),ctx)
            self.assertEqual(ctx.user_data[mf.KEY]["category"],"christmas_someone")
            self.assertIn("sudah selesai",render.await_args.args[2])
            q.data="mf:draft"
            await mf.callback(S(callback_query=q),ctx)
            self.assertIn("mf:regularize",{b.callback_data for row in render.await_args.args[3].inline_keyboard for b in row})
            q.data="mf:regularize"
            await mf.callback(S(callback_query=q),ctx)
            self.assertEqual(d["category"],"someone")
            self.assertEqual(d["body"],"Keep this")
            self.assertEqual(d["recipient"]["id"],444)
            self.assertEqual(d["photo"],"file")

    async def test_member_start_seasonal_deeplink(self):
        rec={"id":1,"status":"Active"}
        ctx=S(args=["unsent_christmas"],bot=S())
        upd=S(message=S(),effective_user=S(id=777),effective_chat=S(type="private"))
        with patch.object(member,"get_member_record",AsyncMock(return_value=rec)),patch.object(member,"refresh_member_access",AsyncMock(return_value=(rec,None,None))),patch.object(mf,"cmd",AsyncMock()) as cmd:
            await member.start_cmd(upd,ctx)
        cmd.assert_awaited_once_with(upd,ctx,christmas=True)


class SeasonalPublication(unittest.IsolatedAsyncioTestCase):
    def d(self,category="christmas"):
        return {"key":"k","category":category,"body":"Merry Christmas","photo":None,"song":None,"audio":None,"recipient":None}

    async def test_buttons_and_ledger_are_same_pipeline(self):
        ch=S(id=-10023456)
        for category,live,expected,urltail in (
            ("christmas",True,"🎄 Kirim menfess","unsent_christmas"),
            ("random",True,"🎄 Kirim menfess","unsent"),
            ("random",False,"Kirim menfess","unsent")):
            bot=FakeBot();d=self.d(category)
            with patch.object(mf,"seasonal",return_value=live),patch.object(mf,"blocked_word",AsyncMock(return_value=False)),patch.object(mf,"gate",AsyncMock(return_value=(ch,None,[]))) as gate,patch.object(mf,"reserve",AsyncMock(return_value=(1,None))) as reserve,patch.object(mf,"save_delivery",AsyncMock()) as save:
                result=await mf.publish(bot,777,d,ch)
            gate.assert_awaited_once()
            reserve.assert_awaited_once_with(777,d,ch)
            save.assert_awaited_once()
            self.assertIn("Menfess terbit",result)
            button=bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
            self.assertEqual(button.text,expected)
            self.assertTrue(button.url.endswith("start="+urltail))
            self.assertNotIn("MF-",bot.send_message.await_args.args[1])

    async def test_expired_event_never_reserves_or_sends(self):
        bot=FakeBot();d=self.d()
        with patch.object(mf,"seasonal",return_value=False),patch.object(mf,"reserve",AsyncMock()) as reserve:
            result=await mf.publish(bot,777,d,S(id=-10023456))
        reserve.assert_not_awaited()
        bot.send_message.assert_not_awaited()
        self.assertEqual(result,mf.EVENT_CLOSED)

    async def test_event_ends_after_reservation(self):
        bot=FakeBot();d=self.d();ch=S(id=-10023456)
        with patch.object(mf,"seasonal",side_effect=[True,True,False]),patch.object(mf,"blocked_word",AsyncMock(return_value=False)),patch.object(mf,"gate",AsyncMock(return_value=(ch,None,[]))),patch.object(mf,"reserve",AsyncMock(return_value=(1,None))),patch.object(mf,"save_delivery",AsyncMock()) as save:
            result=await mf.publish(bot,777,d,ch)
        save.assert_awaited_once_with(1,"failed")
        bot.send_message.assert_not_awaited()
        self.assertEqual(result,mf.EVENT_CLOSED)
        self.assertNotEqual(d["key"],"k")

    async def test_recipient_revalidation_for_seasonal_direct_message(self):
        bot=FakeBot();d=self.d("christmas_someone");ch=S(id=-10023456)
        d["recipient"]={"id":888,"username":"rp"}
        with patch.object(mf,"seasonal",return_value=True),patch.object(mf,"blocked_word",AsyncMock(return_value=False)),patch.object(mf,"gate",AsyncMock(return_value=(ch,None,[]))),patch.object(mf,"resolve_recipient",AsyncMock(return_value={"id":999,"username":"rp"})),patch.object(mf,"reserve",AsyncMock()) as reserve:
            result=await mf.publish(bot,777,d,ch)
        self.assertIn("Penerima tidak valid",result)
        reserve.assert_not_awaited()
        bot.send_message.assert_not_awaited()
