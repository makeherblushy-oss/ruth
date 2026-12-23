"""Registration regression: legacy member_code NOT NULL; existing IDs untouched."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace as S
from test_ruthless import Conn
from bot import database as db
from bot.lifecycle import ensure_registered

class LegacyRegistrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_member_code_in_first_insert(self):
        class Strict(Conn):
            async def fetchval(self,q,*a):
                if 'INSERT INTO users' in q:
                    assert 'member_code' in q and 'nextval' in q
                    assert a[-1]=='RTH'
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
