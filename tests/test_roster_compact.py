"""Roster ordinals are display-only; permanent codes and callbacks remain stable."""
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,patch
from test_ruthless import Conn
from bot import database as db
from bot.handlers import dashboard,member,member_callbacks


def row(i,status="Active",role="Member"):
    return dict(id=i,member_code=f"RTH-{i+50:04d}",display_name=f"Member {i}",
                status=status,username=None,role_name=role)


class RosterConnection(Conn):
    def __init__(self,rows):
        super().__init__()
        self.rows=rows
    def filtered(self,q,args):
        # Model the SQL scopes; verify actual query contains each scope predicate.
        if "LEFT JOIN memberships" in q:
            assert "m.status='Active'" in q and "m.status IN ('Restricted','Banned')" in q
            assert "COALESCE(m.status,'Inactive')<>'Active'" in q
            view=args[1]
            role=args[2] if "COUNT(*)" in q else args[3]
            rows=[r for r in self.rows if (
                view=="all" or view=="active" and r["status"]=="Active"
                or view=="history" and r["status"]!="Active"
                or view=="sanctions" and r["status"] in ("Restricted","Banned"))]
            return [r for r in rows if not role or r["role_name"]==role]
        assert "m.status='Active'" in q or "status='Active'" in q
        return [r for r in self.rows if r["status"]=="Active"]
    async def fetch(self,q,*args):
        self.queries.append((q,args))
        rows=self.filtered(q,args)
        off=(args[2] if "LEFT JOIN memberships" in q else args[1]) if args else 0
        return rows[off:off+7] if args else rows[:25]
    async def fetchval(self,q,*args):
        self.queries.append((q,args))
        return len(self.filtered(q,args))


class CompactRosterTests(unittest.IsolatedAsyncioTestCase):
    async def test_staff_active_default_and_history_all_independent(self):
        rows=[row(1),row(2,"Left"),row(3,"Banned"),row(4,"Restricted"),row(5,"Inactive"),row(10)]
        conn=RosterConnection(rows)
        text,kb=await dashboard._list_members(conn)
        labels=[b.text for buttons in kb.inline_keyboard for b in buttons]
        self.assertIn("Anggota aktif",text)
        self.assertIn("01 · Member 1",labels)
        self.assertIn("02 · Member 10",labels)
        self.assertNotIn("02 · Member 2",labels)
        self.assertIn("dash:person:10",str(kb))
        self.assertNotIn("dash:person:2",str(kb))
        self.assertIn("dash:view:history",str(kb))
        _,kb=await dashboard._list_members(conn,view="history")
        self.assertIn("Keluar",str(kb))
        self.assertIn("Diban",str(kb))
        self.assertNotIn("dash:person:1",str(kb))
        _,kb=await dashboard._list_members(conn,view="all")
        self.assertIn("dash:person:1",str(kb))
        self.assertIn("dash:person:2",str(kb))
        _,kb=await dashboard._list_members(conn,view="sanctions")
        self.assertIn("dash:person:3",str(kb))
        self.assertIn("dash:person:4",str(kb))
        self.assertNotIn("dash:person:2",str(kb))

    async def test_staff_page_ordinal_role_and_search_retained(self):
        rows=[row(i,role="Member") for i in range(1,9)]
        conn=RosterConnection(rows)
        scope=dict(view="active",search="Member_",offset=6,role="Member")
        ctx=S(user_data={"staff_list_scope":scope})
        _,kb=await dashboard._render_staff_list(conn,ctx)
        self.assertIn("07 · Member 7",str(kb))
        self.assertIn("dash:page:0",str(kb))
        self.assertEqual(conn.queries[-1][1],("%Member\\_%","active",6,"Member"))
        # Removing rows on the current final page returns to the last valid page.
        conn.rows=rows[:3]
        _,kb=await dashboard._render_staff_list(conn,ctx)
        self.assertEqual(scope["offset"],0)
        self.assertEqual(scope["role"],"Member")
        self.assertEqual(scope["search"],"Member_")
        self.assertIn("03 · Member 3",str(kb))

    async def test_public_directory_excludes_departures_and_callback_uses_sql_id(self):
        conn=RosterConnection([row(10),row(20,"Left"),row(90)])
        text,kb=await member_callbacks._directory(conn)
        self.assertIn("Anggota aktif",text)
        self.assertIn("01 · Member 10",str(kb))
        self.assertIn("02 · Member 90",str(kb))
        self.assertIn("mem:member:90:all:0",str(kb))
        self.assertNotIn("mem:member:20:",str(kb))
        self.assertNotIn("RTH-0140",str(kb))
        _,kb=await member_callbacks._directory(conn,6,"","all")
        self.assertIn("02 · Member 90",str(kb))
        # Details still show the actual stable Member ID.
        detail_conn=S(fetchrow=AsyncMock(return_value=row(90)))
        text,_=await member_callbacks._directory_profile(detail_conn,90,"all",0)
        self.assertIn("RTH-0140",text)
        self.assertIn("m.status='Active'",detail_conn.fetchrow.await_args.args[0])

    async def test_legacy_members_command_filters_departed_and_shows_actual_id(self):
        conn=RosterConnection([row(10),row(20,"Left"),row(90)])
        msg=S(reply_text=AsyncMock())
        with patch.object(db,"POOL",conn):
            await member.member_list_cmd.__wrapped__(S(message=msg),S())
        text=msg.reply_text.await_args.args[0]
        self.assertIn("ANGGOTA AKTIF (2)",text)
        self.assertIn("01 · <b>Member 10",text)
        self.assertIn("02 · <b>Member 90",text)
        self.assertIn("RTH-0140",text)
        self.assertNotIn("Member 20",text)

    async def test_lists_never_update_membership_or_code(self):
        conn=RosterConnection([row(10),row(20,"Banned"),row(90)])
        for view in dashboard.STAFF_VIEW_TITLES:
            await dashboard._list_members(conn,view=view)
        await member_callbacks._directory(conn)
        self.assertFalse(any("UPDATE " in q or "DELETE " in q or "INSERT " in q for q,args in conn.queries))
