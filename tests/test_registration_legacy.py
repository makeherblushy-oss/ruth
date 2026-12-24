"""Registration regression: legacy member_code NOT NULL; existing IDs untouched."""
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace as S
from test_ruthless import Conn
from bot import database as db
from bot.lifecycle import ensure_registered

class LegacyRegistrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_member_code_in_first_insert(self):
        class Strict(Conn):
            async def fetchval(self,q,*a):
                if 'INSERT INTO users' in q:
                    assert 'member_code' in q and 'nextval' not in q
                    assert a[-1]=='RTH-0007'
                return await super().fetchval(q,*a)
        conn=Strict()
        with patch.object(db,"POOL",conn):
            result=await ensure_registered(S(id=191,username=None,full_name="Legacy Test",first_name="Legacy"),activate=True)
        self.assertEqual(result,("RTH-0007",True))
        self.assertFalse(any("UPDATE users SET member_code" in q for q,_ in conn.queries))
        self.assertTrue(any("INSERT INTO memberships" in q for q,_ in conn.queries))

    async def test_conflicting_legacy_code_is_not_overwritten(self):
        class Strict(Conn):
            tries=0
            async def fetchval(self,q,*a):
                if 'INSERT INTO users' in q:
                    self.tries+=1
                    return None if self.tries==1 else 8
                return await super().fetchval(q,*a)
        conn=Strict()
        with patch.object(db,"POOL",conn):
            result=await ensure_registered(S(id=191,username="legacy",full_name="Legacy Test",first_name="Legacy"),activate=True)
        self.assertEqual(result,("RTH-0008",True))
        self.assertEqual(conn.tries,2)

    async def test_public_code_is_independent_of_database_row_id(self):
        class Independent(Conn):
            async def fetchval(self,q,*a):
                if 'RETURNING id' in q:
                    self.queries.append((q,a))
                    self.assertion = a[-1]
                    return 900
                if 'member_code_highwater' in q:
                    return '60'
                if 'MAX(substring' in q:
                    return 57
                return await super().fetchval(q,*a)
        conn=Independent()
        with patch.object(db,"POOL",conn):
            result=await ensure_registered(S(id=191,username=None,full_name="Fixture",first_name="Fixture"))
        self.assertEqual(result,("RTH-0061",True))
        self.assertEqual(conn.assertion,"RTH-0061")
        self.assertTrue(any("UPDATE bot_settings" in q and a==("61",) for q,a in conn.queries))
        self.assertTrue(any("INSERT INTO memberships" in q and a==(900,) for q,a in conn.queries))

    async def test_existing_member_never_touches_counter(self):
        conn=Conn()
        conn.existing={"id":900,"member_code":"RTH-0002"}
        with patch.object(db,"POOL",conn):
            result=await ensure_registered(S(id=191,username=None,full_name="Fixture",first_name="Fixture"),activate=True)
        self.assertEqual(result,("RTH-0002",False))
        self.assertFalse(any("member_code_highwater" in q or "INSERT INTO users" in q for q,a in conn.queries))

    async def test_manual_high_code_moves_counter_forward(self):
        class Imported(Conn):
            async def fetchval(self,q,*a):
                if 'member_code_highwater' in q:return '60'
                if 'MAX(substring' in q:return 81
                return await super().fetchval(q,*a)
        conn=Imported()
        with patch.object(db,"POOL",conn):
            result=await ensure_registered(S(id=191,username=None,full_name="Fixture",first_name="Fixture"),activate=True)
        self.assertEqual(result,("RTH-0082",True))
        self.assertTrue(any("UPDATE bot_settings" in q and a==("82",) for q,a in conn.queries))

    async def test_register_command_returns_allocated_public_code(self):
        from bot.handlers import member
        conn=Conn()
        user=S(id=191,username="fixture",full_name="Fixture",first_name="Fixture")
        message=S(reply_text=AsyncMock())
        update=S(effective_user=user,message=message,effective_chat=S(type="private"))
        context=S(bot=S(get_chat_member=AsyncMock(return_value=S(status="member"))))
        with patch.object(db,"POOL",conn),patch.object(member,"get_member_record",AsyncMock(return_value=None)):
            await member.register_cmd(update,context)
        self.assertIn("RTH-0007",message.reply_text.await_args.args[0])
        self.assertTrue(any("UPDATE bot_settings" in q and a==("7",) for q,a in conn.queries))
