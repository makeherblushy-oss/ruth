import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,patch
import test_ruthless
from bot import database as db
from bot.handlers import christmas as c

class Conn:
    def __init__(self, state):self.state=state;self.calls=[]
    def acquire(self):return self
    async def __aenter__(self):return self
    async def __aexit__(self,*a):return False
    async def fetchval(self,q,*a):
        self.calls.append((q,a))
        if "value='sending'" in q and self.state=="scheduled":
            self.state="sending"
            return "sending"
        return None
    async def execute(self,q,*a):
        self.calls.append((q,a))
        if "value=$2" in q:self.state=a[1]

class ChristmasGreetingTest(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_and_before_midnight_no_send(self):
        ctx=S(bot=S(send_photo=AsyncMock(),get_me=AsyncMock(return_value=S(username="fixturebot"))))
        with patch.object(db,"POOL",Conn("off")):
            await c.scheduled_greeting(ctx,datetime(2026,12,25,0,0,tzinfo=ZoneInfo("Asia/Jakarta")))
            ctx.bot.send_photo.assert_not_awaited()
        con=Conn("scheduled")
        with patch.object(db,"POOL",con):
            await c.scheduled_greeting(ctx,datetime(2026,12,24,23,59,tzinfo=ZoneInfo("Asia/Jakarta")))
            self.assertEqual(con.state,"scheduled")
            ctx.bot.send_photo.assert_not_awaited()

    async def test_explicit_armed_once(self):
        ctx=S(bot=S(send_photo=AsyncMock(),get_me=AsyncMock(return_value=S(username="fixturebot"))))
        con=Conn("scheduled")
        with patch.object(db,"POOL",con):
            now=datetime(2026,12,25,0,1,tzinfo=ZoneInfo("Asia/Jakarta"))
            await c.scheduled_greeting(ctx,now)
            await c.scheduled_greeting(ctx,now)
            ctx.bot.send_photo.assert_awaited_once()
            self.assertEqual(con.state,"sent")
            self.assertIn("start=christmas",str(ctx.bot.send_photo.await_args.kwargs["reply_markup"]))
