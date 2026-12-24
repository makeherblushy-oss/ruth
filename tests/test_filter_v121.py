"""V1.2.1 regression fixtures: no production Telegram or PostgreSQL calls."""
from datetime import datetime, timezone
import html
import re
import unittest
from types import SimpleNamespace as S
from unittest.mock import AsyncMock, patch

# Imports offline settings fixture before application modules.
from test_ruthless import Conn
from bot import database as db
from bot.handlers import filter_watcher as fw, filter_system as fs, social
from bot.config import settings


class Store(Conn):
    def __init__(self):
        super().__init__()
        self.flags = {
            "anti_flood":"on", "anti_link":"on", "filter_enabled":"on",
            "filter_min_level":"1", "filter_auto_delete":"on", "filter_notify_admin":"off",
        }
        self.exempt = False
        self.words = []
        self.records = []
        self.log_rows = []
        self.rank_row = None
        self.rank_rows = []

    async def fetchval(self,q,*args):
        self.queries.append((q,args))
        if "filter_exemptions" in q:
            return 1 if self.exempt else None
        if "bot_settings" in q:
            return self.flags.get(args[0])
        if "COUNT(*) FROM forbidden_words" in q:
            return len(self.words)
        if "COUNT(*) FROM filter_logs" in q:
            return len(self.log_rows)
        raise AssertionError((q,args))

    async def execute(self,q,*args):
        self.queries.append((q,args))
        if "INSERT INTO filter_logs" in q:
            self.records.append(args)
        if "DELETE FROM forbidden_words" in q:
            self.words=[]
            return "DELETE 1"
        return "UPDATE 1"

    async def fetch(self,q,*args):
        self.queries.append((q,args))
        if "FROM forbidden_words WHERE level" in q:
            return [r for r in self.words if r["level"]>=args[0]]
        if "FROM forbidden_words" in q:
            if "LIMIT" in q:
                return self.words[args[1]:args[1]+args[0]]
            return self.words[:]
        if "FROM filter_logs" in q:
            return self.log_rows[args[1]:args[1]+args[0]]
        if "FROM ranked" in q:
            return self.rank_rows
        raise AssertionError((q,args))

    async def fetchrow(self,q,*args):
        self.queries.append((q,args))
        if "FROM ranked" in q:
            return self.rank_row
        raise AssertionError((q,args))


class FilterV121(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn=Store()
        self.old=db.POOL
        db.POOL=self.conn
        fw._FLOOD_BUCKETS.clear()
        fw._FLOOD_NOTICE.clear()
        self.member=S(id=42,is_bot=False,username=None,mention_html=lambda:"<b>Member</b>")
        self.chat=S(id=settings.main_group_id,type="supergroup",send_message=AsyncMock())
        self.message=S(text="ordinary",caption=None,entities=(),caption_entities=(),delete=AsyncMock(return_value=True))
        self.update=S(message=self.message,effective_user=self.member,effective_chat=self.chat)
        self.context=S()
        self.record={"id":5,"status":"Active","hierarchy_level":6}
        self.get=patch.object(fw,"get_member_record",AsyncMock(return_value=self.record))
        self.get.start()
        self.audit=patch.object(fw,"log_moderation_action",AsyncMock()).start()

    async def asyncTearDown(self):
        self.get.stop()
        patch.stopall()
        db.POOL=self.old

    def test_literal_unicode_phrase_and_severity(self):
        rows=[{"word":"bad","level":1},{"word":"bad news","level":4},{"word":"c++","level":3}]
        self.assertIsNone(fw.match_forbidden("badger notepad",rows))
        self.assertEqual(fw.match_forbidden("ＢＡＤ    news\n!",rows),("bad news",4))
        self.assertEqual(fw.match_forbidden("please try C++",rows),("c++",3))
        self.assertIsNone(fw.match_forbidden("ordinary",rows))

    async def test_shared_settings_and_minimum_level(self):
        self.conn.words=[{"word":"bad","level":1},{"word":"worse","level":3}]
        self.conn.flags["filter_min_level"]="3"
        self.assertIsNone(await fw.forbidden_match(self.conn,"bad"))
        self.assertEqual(await fw.forbidden_match(self.conn,"worse"),("worse",3))
        self.conn.flags["filter_enabled"]="off"
        self.assertIsNone(await fw.forbidden_match(self.conn,"worse"))

    def test_native_url_and_caption_entities(self):
        self.message.text="go here"
        self.message.entities=(S(type="text_link",url="https://example.invalid"),)
        self.assertTrue(fw.has_link(self.message))
        self.message.entities=(S(type="text_link",url="tg://user?id=42"),)
        self.assertFalse(fw.has_link(self.message))
        self.message.caption_entities=(S(type="url"),)
        self.assertTrue(fw.has_link(self.message))

    async def test_media_only_activity_no_service_count(self):
        self.message.text=None
        self.message.sticker=S(file_id="s")
        await fw.monitor_group_messages(self.update,self.context)
        self.assertTrue(any("message_count" in q and a==(5,None) for q,a in self.conn.queries))
        self.conn.queries=[]
        self.message.sticker=None
        self.message.new_chat_members=[self.member]
        await fw.monitor_group_messages(self.update,self.context)
        self.assertEqual(self.conn.queries,[])

    async def test_log_group_and_unknown_group_skipped(self):
        self.chat.id=settings.log_group_id
        await fw.monitor_group_messages(self.update,self.context)
        self.chat.id=-55555
        await fw.monitor_group_messages(self.update,self.context)
        self.assertEqual(self.conn.queries,[])

    async def test_exemption_applies_before_all_guards(self):
        self.conn.exempt=True
        self.conn.words=[{"word":"ordinary","level":4}]
        self.message.entities=(S(type="text_link",url="https://example.invalid"),)
        for _ in range(settings.anti_flood_limit+2):
            await fw.monitor_group_messages(self.update,self.context)
        self.message.delete.assert_not_awaited()
        self.assertEqual(self.conn.records,[])
        self.assertEqual(fw._FLOOD_BUCKETS,{})
        self.assertTrue(any("target_type='user'" in q for q,_ in self.conn.queries))

    async def test_flood_respects_switch_and_auto_delete_and_notice(self):
        self.conn.flags["anti_flood"]="off"
        for _ in range(settings.anti_flood_limit+2):
            await fw.monitor_group_messages(self.update,self.context)
        self.message.delete.assert_not_awaited()
        self.assertEqual(self.conn.records,[])
        self.assertEqual(fw._FLOOD_BUCKETS,{})
        self.conn.flags.update(anti_flood="on",filter_auto_delete="off")
        for _ in range(settings.anti_flood_limit+2):
            await fw.monitor_group_messages(self.update,self.context)
        self.message.delete.assert_not_awaited()
        self.assertEqual(len(self.conn.records),2)
        self.assertIn("delete=off",self.conn.records[-1][-1])
        self.assertEqual(self.chat.send_message.await_count,1)
        self.audit.assert_not_awaited()

    async def test_log_tracks_actual_link_delete_result(self):
        self.message.entities=(S(type="text_link",url="https://example.invalid"),)
        self.message.delete.side_effect=RuntimeError("no permission")
        await fw.monitor_group_messages(self.update,self.context)
        self.assertEqual(self.conn.records[0][2],"Anti-link")
        self.assertIn("delete=failed",self.conn.records[0][-1])
        self.audit.assert_not_awaited()

    async def test_level_one_log_uses_filter_logs_no_warning(self):
        self.conn.words=[{"word":"ordinary","level":1}]
        await fw.monitor_group_messages(self.update,self.context)
        self.assertTrue(any("INSERT INTO filter_logs" in q for q,_ in self.conn.queries))
        self.assertFalse(any("INSERT INTO warnings" in q for q,_ in self.conn.queries))
        self.message.delete.assert_not_awaited()
        self.assertIn("delete=n/a",self.conn.records[-1][-1])

    async def test_level_three_warning_and_successful_delete(self):
        self.conn.words=[{"word":"ordinary","level":3}]
        self.conn.flags["filter_notify_admin"]="on"
        await fw.monitor_group_messages(self.update,self.context)
        self.message.delete.assert_awaited_once()
        self.assertTrue(any("INSERT INTO warnings" in q for q,_ in self.conn.queries))
        self.assertIn("delete=ok",self.conn.records[-1][-1])
        self.assertIn("warn=ok",self.conn.records[-1][-1])
        self.audit.assert_awaited_once()

    async def test_wordlist_safe_long_pages_and_log_tracking(self):
        self.conn.words=[{"id":i,"word":"😀"*127+"<","level":2} for i in range(60)]
        text,page,pages=await fs.render_wordlist_page(self.conn,2)
        self.assertEqual((page,pages),(2,3))
        plain=html.unescape(re.sub(r"<[^>]*>","",text))
        self.assertLess(len(plain.encode("utf-16-le"))//2,4096)
        self.assertIn("Halaman 2/3",text)
        self.assertTrue(any("OFFSET" in q and a==(20,20) for q,a in self.conn.queries))
        row={"chat_id":1,"user_id":55,"word":"<bad>","action_taken":"word L1; delete=n/a; warn=n/a",
             "created_at":datetime(2026,12,24,0,tzinfo=timezone.utc)}
        self.conn.log_rows=[row,{**row,"action_taken":"Level 3"}]
        text,_,_=await fs.render_filterlog_page(self.conn,1)
        self.assertIn("&lt;bad&gt;",text)
        self.assertIn("teguran saja",text)
        self.assertIn("hasil hapus belum tercatat",text)

    async def test_logs_and_wordlist_redirect_group_to_pm(self):
        msg=S(reply_text=AsyncMock())
        upd=S(message=msg,effective_chat=self.chat)
        ctx=S(args=[])
        await fs.filterlogs_cmd.__wrapped__(upd,ctx)
        await fs.wordlist_cmd.__wrapped__(upd,ctx)
        self.assertEqual(self.conn.queries,[])
        self.assertTrue(all("PM" in c.args[0] for c in msg.reply_text.await_args_list))

    async def test_reset_requires_token_and_refuses_changed_rule_set(self):
        self.conn.words=[{"id":1,"word":"bad","level":1}]
        msg=S(reply_text=AsyncMock())
        upd=S(message=msg,effective_chat=S(type="private"),effective_user=self.member)
        ctx=S(args=[],user_data={})
        with patch.object(fs,"log_moderation_action",AsyncMock()):
            await fs.resetfilter_cmd.__wrapped__(upd,ctx)
            token=ctx.user_data["filter_reset"]["token"]
            self.assertEqual(len(self.conn.words),1)
            ctx.args=["confirm","💣"]
            await fs.resetfilter_cmd.__wrapped__(upd,ctx)
            self.assertEqual(len(self.conn.words),1)
            self.conn.words.append({"id":2,"word":"more","level":2})
            ctx.args=["confirm",token]
            await fs.resetfilter_cmd.__wrapped__(upd,ctx)
            self.assertEqual(len(self.conn.words),2)
            ctx.args=[]
            await fs.resetfilter_cmd.__wrapped__(upd,ctx)
            ctx.args=["confirm",ctx.user_data["filter_reset"]["token"]]
            await fs.resetfilter_cmd.__wrapped__(upd,ctx)
            self.assertEqual(self.conn.words,[])
            self.assertFalse(any("TRUNCATE" in q for q,_ in self.conn.queries))

    async def test_rank_and_top_share_active_population_tie_break(self):
        row={"id":1,"member_code":"RTH-0001","display_name":"Member","message_count":3,"position":1,"total":2}
        self.conn.rank_row=row
        self.conn.rank_rows=[row]
        msg=S(reply_text=AsyncMock(),reply_to_message=None)
        upd=S(message=msg)
        ctx=S(args=[],user_data={"member":{"id":1}})
        await social.rank_cmd.__wrapped__(upd,ctx)
        await social.top_cmd.__wrapped__(upd,ctx)
        self.assertTrue(all("WHERE m.status='Active'" in q and "u.id ASC" in q for q,_ in self.conn.queries))
        self.assertIn("#1 dari 2",msg.reply_text.await_args_list[0].args[0])
        self.assertIn("TOP PESAN TERCATAT",msg.reply_text.await_args_list[1].args[0])
        self.conn.rank_row=None
        await social.rank_cmd.__wrapped__(upd,ctx)
        self.assertIn("tidak termasuk anggota aktif",msg.reply_text.await_args.args[0])


if __name__=="__main__":
    unittest.main()
