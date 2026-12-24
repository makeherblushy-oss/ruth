"""Explicit one-time compaction preserves internal identity and audits mappings."""
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch
from copy import deepcopy
from test_ruthless import Conn
from bot import database as db
from bot.handlers import member_codes as codes


def fixture():
    return [
        {"id":9,"telegram_id":101,"member_code":"RTH-0001","display_name":"First"},
        {"id":4,"telegram_id":102,"member_code":"RTH-0002","display_name":"Second"},
        {"id":91,"telegram_id":103,"member_code":"RTH-0050","display_name":"Third"},
        {"id":55,"telegram_id":104,"member_code":"RTH-0051","display_name":"Fourth"},
    ]


class FakeDatabase(Conn):
    def __init__(self):
        super().__init__()
        self.rows=fixture()
        self.settings={"member_code_highwater":"100"}
        self.audit=[]
        self.fail_audit=False
        self.snapshot=None

    def transaction(self):
        return self
    async def __aenter__(self):
        # Pool and tx share interface: snapshot lazily on first SQL.
        return self
    async def __aexit__(self,typ,*a):
        if typ and self.snapshot:
            self.rows,self.settings,self.audit=deepcopy(self.snapshot)
        self.snapshot=None

    async def fetch(self,q,*a):
        self.queries.append((q,a))
        return deepcopy(self.rows)
    async def fetchval(self,q,*a):
        self.queries.append((q,a))
        if "FOR UPDATE" in q:return self.settings["member_code_highwater"]
        if a:return self.settings.get(a[0])
        return None

    async def execute(self,q,*a):
        self.queries.append((q,a))
        if not self.snapshot:self.snapshot=deepcopy((self.rows,self.settings,self.audit))
        if q.startswith("UPDATE users"):
            code,uid,tg,expected=a
            if any(r["member_code"]==code for r in self.rows):raise AssertionError("UNIQUE")
            match=next((r for r in self.rows if r["id"]==uid and r["telegram_id"]==tg and r["member_code"]==expected),None)
            if not match:return "UPDATE 0"
            match["member_code"]=code;return "UPDATE 1"
        if "INSERT INTO moderation_logs" in q:
            if self.fail_audit:raise RuntimeError("DB audit failed")
            self.audit.append(a)
        if "UPDATE bot_settings" in q:self.settings["member_code_highwater"]=a[0]
        if "INSERT INTO bot_settings(key,value) VALUES" in q:self.settings[a[0]]=a[1]
        return "OK"


class MemberCodesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn=FakeDatabase()
        self.old=db.POOL;db.POOL=self.conn
    async def asyncTearDown(self):
        db.POOL=self.old

    def test_plan_order_does_not_change_internal_ids(self):
        plan=codes.make_plan(fixture(),"RTH")
        self.assertEqual([m.new for m in plan],["RTH-0001","RTH-0002","RTH-0003","RTH-0004"])
        self.assertEqual([(m.uid,m.telegram_id) for m in plan],[(9,101),(4,102),(91,103),(55,104)])
        data=fixture();data[0]["member_code"]="OTHER-0001"
        with self.assertRaises(codes.CompactionRefused):codes.make_plan(data,"RTH")

    async def test_commit_audits_and_resets_only_public_counter(self):
        original=[(r["id"],r["telegram_id"],r["display_name"]) for r in self.conn.rows]
        plan=await codes.read_plan(self.conn)
        self.assertEqual(await codes.compact(codes.plan_digest(plan),1,"batch"),(2,4))
        self.assertEqual(self.conn.settings["member_code_highwater"],"4")
        self.assertEqual(original,[(r["id"],r["telegram_id"],r["display_name"]) for r in self.conn.rows])
        self.assertEqual(len(self.conn.audit),2)
        self.assertIn('"old":"RTH-0050","new":"RTH-0003"',self.conn.audit[0][-1])
        self.assertIn(codes.DONE,self.conn.settings)
        self.assertTrue(any("pg_advisory_xact_lock(20261224017)" in q for q,a in self.conn.queries))
        self.assertTrue(any("FROM users" in q and "FOR UPDATE" in q for q,a in self.conn.queries))
        with self.assertRaises(codes.CompactionRefused):
            await codes.compact(codes.plan_digest(await codes.read_plan(self.conn)),1,"another")

    async def test_collision_with_other_old_code_is_safe(self):
        self.conn.rows[2]["member_code"]="RTH-0004"
        self.conn.rows[3]["member_code"]="RTH-0005"
        # Current 0004 becomes 0003 and 0005 becomes 0004, so a two-phase
        # update is required even when order is by SQL row id.
        self.assertEqual(await codes.compact(codes.plan_digest(await codes.read_plan(self.conn)),1,"batch"),(2,4))
        self.assertEqual([r["member_code"] for r in self.conn.rows],["RTH-0001","RTH-0002","RTH-0003","RTH-0004"])

    async def test_stale_preview_and_audit_failure_roll_back(self):
        digest=codes.plan_digest(await codes.read_plan(self.conn))
        self.conn.rows[-1]["member_code"]="RTH-0060"
        with self.assertRaises(codes.CompactionRefused):await codes.compact(digest,1,"batch")
        self.assertFalse(self.conn.audit)
        self.assertEqual(self.conn.settings["member_code_highwater"],"100")
        plan=await codes.read_plan(self.conn)
        self.conn.fail_audit=True
        with self.assertRaises(RuntimeError):await codes.compact(codes.plan_digest(plan),1,"batch")
        self.assertEqual(self.conn.rows[-1]["member_code"],"RTH-0060")
        self.assertEqual(self.conn.rows[2]["member_code"],"RTH-0050")
        self.assertNotIn(codes.DONE,self.conn.settings)

    async def test_operator_pm_preview_and_confirm_scope(self):
        owner=S(id=1);chat=S(id=1,type="private")
        message=S(reply_text=AsyncMock(return_value=S(message_id=10)))
        update=S(effective_user=owner,effective_chat=chat,message=message)
        ctx=S(user_data={})
        await codes.rapikanid_cmd(update,ctx)
        self.assertIn("RTH-0050 → RTH-0003",message.reply_text.await_args.args[0])
        state=ctx.user_data[codes.KEY]
        q=S(data=f"compactid:yes:{state['nonce']}",from_user=owner,
            message=S(chat=chat,chat_id=1,message_id=11),answer=AsyncMock(),edit_message_text=AsyncMock())
        await codes.rapikanid_callback(S(callback_query=q),ctx)
        self.assertIn("tidak berlaku",q.answer.await_args.args[0])
        self.assertNotIn(codes.DONE,self.conn.settings)
        q.message.message_id=10
        await codes.rapikanid_callback(S(callback_query=q),ctx)
        self.assertIn("2 kode diperbarui",q.edit_message_text.await_args.args[0])
        self.assertNotIn(codes.KEY,ctx.user_data)

    async def test_nonoperator_and_group_denied(self):
        with self.assertRaises(codes.CompactionRefused):
            await codes.compact("invalid",2,"batch")
        msg=S(reply_text=AsyncMock())
        ctx=S(user_data={})
        await codes.rapikanid_cmd(S(effective_user=S(id=1),effective_chat=S(id=-100,type="group"),message=msg),ctx)
        self.assertIn("chat pribadi",msg.reply_text.await_args.args[0])
        self.assertFalse(ctx.user_data)
        self.assertFalse(self.conn.queries)
