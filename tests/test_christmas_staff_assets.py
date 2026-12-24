import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,patch
from test_ruthless import Conn
from bot.handlers import christmas as c

class ChristmasAssetsTest(unittest.IsolatedAsyncioTestCase):
    def test_member_menu_excludes_staff_art(self):
        kb=str(c.pack_menu()[1])
        self.assertNotIn("Greeting",kb)
        self.assertNotIn("Banner",kb)
        self.assertIn("Photocard",kb)
        self.assertIn("Story",kb)
        self.assertIn("Frame PNG",kb)

    async def test_old_member_button_never_sends_static(self):
        q=S(from_user=S(id=17),message=S(chat_id=17))
        with patch.object(c,"available",return_value=True),patch.object(c,"_active",AsyncMock(return_value=True)),patch.object(c,"_enqueue",AsyncMock()) as send:
            await c.action(q,S(),"mem:christmas:greeting")
            send.assert_not_awaited()

    async def test_staff_callback_denied_to_member(self):
        q=S(from_user=S(id=17),message=S(chat_id=17))
        with patch.object(c,"seasonal",return_value=True),patch.object(c,"_staff_active",AsyncMock(return_value=False)),patch.object(c,"_send_art",AsyncMock()) as send:
            await c.staff_action(q,S(),"dash:christmas:banner")
            send.assert_not_awaited()

    async def test_staff_static_sends_only_to_pm(self):
        q=S(from_user=S(id=17),message=S(chat_id=17))
        context=S()
        with patch.object(c,"seasonal",return_value=True),patch.object(c,"_staff_active",AsyncMock(return_value=True)),patch.object(c,"_send_art",AsyncMock()) as send:
            await c.staff_action(q,context,"dash:christmas:banner")
            send.assert_awaited_once_with(context,17,17,"banner")

    async def test_low_level_static_send_checks_staff(self):
        ctx=S(bot=S(send_document=AsyncMock()))
        with patch.object(c,"_staff_active",AsyncMock(return_value=False)),patch.object(c,"_active",AsyncMock(return_value=True)):
            with self.assertRaises(PermissionError):
                await c._send_art(ctx,17,17,"greeting")
            ctx.bot.send_document.assert_not_awaited()
