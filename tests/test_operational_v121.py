import os
import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
for k,v in {
    "BOT_TOKEN":"123:offline-fixture","DATABASE_URL":"postgresql://offline",
    "OWNER_ID":"1","MAIN_GROUP_ID":"-100","LOG_GROUP_ID":"-200","ALLOWED_GROUP_IDS":"-100,-200",
    "CIRCLE_NAME":"RUTHLESS","MEMBER_ID_PREFIX":"RTH","TIMEZONE":"Asia/Jakarta",
    "MAX_WARNINGS":"3","DEFAULT_MUTE_MINUTES":"30","ANTI_FLOOD_LIMIT":"5","ANTI_FLOOD_WINDOW_SEC":"10"
}.items():os.environ.setdefault(k,v)
from telegram import User
from telegram.error import TimedOut, BadRequest
from bot import database as db
from bot.handlers import circle, roleplay, greetings
import main


class SnapshotConn:
    def __init__(self):
        self.queries=[]; self.inside=False; self.tx_kwargs={}
    def transaction(self,**kwargs):
        self.tx_kwargs=kwargs;return self
    def acquire(self):return self
    async def __aenter__(self):self.inside=True;return self
    async def __aexit__(self,*args):self.inside=False
    async def fetch(self,query,*params):
        assert self.inside
        self.queries.append(query)
        return []


class ReminderConn:
    def __init__(self):
        self.notice=None
        self.tx_depth=0
        self.calls=[]
        self.event={"id":1,"title":"Natal","event_time":datetime.now(timezone.utc),"description":"-"}
    def acquire(self):return self
    def transaction(self):
        class Tx:
            async def __aenter__(tx):self.tx_depth+=1
            async def __aexit__(tx,*args):self.tx_depth-=1
        return Tx()
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass
    async def execute(self,query,*params):
        self.calls.append((query,params))
        if "UPDATE notifications SET event_type=$1" in query:self.notice=params[0]
        return "UPDATE 1"
    async def fetch(self,query,*params):return [] if self.notice else [{"id":1}]
    async def fetchrow(self,query,*params):return self.event
    async def fetchval(self,query,*params):
        self.calls.append((query,params))
        if "INSERT INTO notifications" in query:
            assert self.tx_depth
            self.notice="EVENT_REMINDER_PENDING"
            return 91
        return 91 if self.notice else None


class EventTests(unittest.IsolatedAsyncioTestCase):
    async def test_reminder_reserves_and_wont_retry_uncertain(self):
        conn=ReminderConn()
        async def uncertain(*a,**kw):
            self.assertEqual(conn.notice,"EVENT_REMINDER_PENDING")
            self.assertEqual(conn.tx_depth,1)
            raise TimedOut()
        bot=S(send_message=AsyncMock(side_effect=uncertain))
        with patch.object(db,"POOL",conn):
            await main.job_event_reminder_30m(S(bot=bot))
            self.assertEqual(conn.notice,"EVENT_REMINDER_UNCERTAIN")
            await main.job_event_reminder_30m(S(bot=bot))
            bot.send_message.assert_awaited_once()
        self.assertTrue(any("UPDATE events SET status='Completed'" in q for q,_ in conn.calls))
        self.assertTrue(any("UPDATE events SET status='Ongoing'" in q for q,_ in conn.calls))

    async def test_cancel_rsvp_preserves_history(self):
        conn=S()
        tx=SnapshotConn()
        conn=tx
        conn.fetchrow=AsyncMock(return_value={"id":1})
        conn.execute=AsyncMock(return_value="UPDATE 1")
        with patch.object(db,"POOL",conn):
            result=await circle.cancel_attendance(1,2)
        self.assertIn("dibatalkan",result)
        self.assertIn("FOR UPDATE",conn.fetchrow.await_args.args[0])
        self.assertIn("status='Cancelled'",conn.execute.await_args.args[0])

    async def test_snapshot_repeatable_read_and_redaction(self):
        conn=SnapshotConn()
        buf,_,count=await main.build_database_backup_buffer(conn)
        result=json.load(buf)
        self.assertEqual(conn.tx_kwargs,{"isolation":"repeatable_read","readonly":True})
        self.assertEqual(count,len(result))
        self.assertIn("verification_sessions",result)
        gate=next(q for q in conn.queries if "verification_sessions" in q)
        scene=next(q for q in conn.queries if "rp_scenes" in q)
        self.assertNotIn("*",gate)
        self.assertNotIn("nonce",gate)
        self.assertNotIn("transcript",scene)

    async def test_opt_out_pm_does_not_require_record(self):
        conn=SnapshotConn()
        conn.execute=AsyncMock(return_value="UPDATE 1")
        msg=S(reply_text=AsyncMock())
        update=S(message=msg,effective_chat=S(type="private"),effective_user=S(id=819))
        with patch.object(db,"POOL",conn):
            await roleplay.leavescene_cmd(update,S())
        self.assertEqual(conn.execute.await_args.args[1:],(None,819))
        msg.reply_text.assert_awaited_once()


class GreetingTests(unittest.TestCase):
    def test_original_templates_and_validation(self):
        greetings.validate_greeting(greetings.DEFAULT_WELCOME,"welcome")
        greetings.validate_greeting(greetings.DEFAULT_BYE,"bye")
        greetings.validate_greeting("<b>Selamat {name}!</b> &amp; <i>happy</i>","welcome")
        with self.assertRaises(ValueError):greetings.validate_greeting("<b>belum ditutup","welcome")
        with self.assertRaises(ValueError):greetings.validate_greeting("<marquee>hello</marquee>","welcome")
        with self.assertRaises(ValueError):greetings.validate_greeting("A"*3501,"welcome")
    def test_placeholders_not_recursively_expanded(self):
        user=User(42,"{circle}",False)
        rendered=greetings._render_greeting_text("{name}",user,100)
        self.assertEqual(rendered,"{circle}")


if __name__=="__main__":unittest.main()
