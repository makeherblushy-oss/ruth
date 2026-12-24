import html
import asyncio
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.dashboard import get_dynamic_setting
from bot.utils.card_generator import generate_member_card
from bot.utils.permissions import get_member_record, is_owner
from bot.lifecycle import refresh_member_access, registration_message
from bot.utils.ui_helper import edit_tracked_panel, smart_render


async def fetch_ic_photo_bytes(context, telegram_id):
    """Explicit IC photo overrides Telegram profile photo, if member supplied one."""
    async with db.POOL.acquire() as conn:
        file_id=await conn.fetchval("SELECT ic_photo_file_id FROM users WHERE telegram_id=$1",telegram_id)
    if file_id:
        try:
            f=await context.bot.get_file(file_id)
            return bytes(await f.download_as_bytearray())
        except Exception:
            # Do not silently replace an intentionally selected IC photo with account picture.
            return None
    return await fetch_telegram_avatar_bytes(context,telegram_id)


async def fetch_telegram_avatar_bytes(context: ContextTypes.DEFAULT_TYPE, telegram_id: int) -> bytes | None:
    """Mengunduh foto profil terbaru pengguna dari Telegram API."""
    try:
        photos = await context.bot.get_user_profile_photos(user_id=telegram_id, limit=1)
        if not photos or not photos.photos:
            return None
        best_photo = photos.photos[0][-1]
        tg_file = await context.bot.get_file(best_photo.file_id)
        data = await tg_file.download_as_bytearray()
        return bytes(data)
    except Exception:
        return None



from bot.utils.panel_flow import keyboard,valid_panel,begin,flow_valid,call_handler
from bot.handlers import christmas, christmas_board

def unsent_enabled():
    return bool(settings.main_channel_id and settings.menfess_channel_id)

def member_home_keyboard(rec=None):
    if rec and rec.get("status")!="Active":
        return keyboard([[("Status saya","mem:check"),("Bantuan","mem:help")]])
    rows=[[("Profil","mem:profile"),("Circle","mem:circle")],
          [("Roleplay","mem:rp"),("Bantuan","mem:help")]]
    if unsent_enabled():
        rows.append([("Unsent · Menfess","mf:home")])
    if rec and rec.get("status")=="Active" and christmas.seasonal():
        rows.append([("Join Christmas","mem:christmas")])
    if rec and (rec.get("hierarchy_level") or 6)<=5 and rec.get("status")=="Active":
        rows.append([("Panel staff","mem:staff_panel")])
    return keyboard(rows)

def home_text(rec):
    status="Akses aktif" if rec.get("status")=="Active" else "Akses terbatas"
    return (f"<b>{html.escape(settings.circle_name)}</b>\n"
            f"<b>{html.escape(rec.get('display_name') or 'Member')}</b>\n"
            f"<code>{html.escape(str(rec.get('member_code') or '—'))}</code> · {html.escape(rec.get('role_name') or 'Member')}\n\n"
            f"<b>{status}</b>\nMau ke mana hari ini?")

def back(action="mem:home",rows=()):
    return keyboard(list(rows),action)

FORMS={
    "name":("Nama baru (maks 64 karakter)","mem:edit_profile"),
    "bio":("Bio baru (maks 250 karakter)","mem:edit_profile"),
    "character":("Nama karakter | Bio singkat","mem:rp"),
    "claim":("Nama face claim","mem:rp"),
    "suggest":("Saran untuk staff","mem:help"),
    "complaint":("Keluhan untuk staff","mem:help"),
    "confess":("Pesan anonim bagi member lain. Staff dapat mengetahui identitas pengirim.","mem:help"),
    "find":("Nama, @username atau Member ID","mem:circle"),
    "help_find":("Cari fitur atau bantuan","mem:help"),
    "report":("Member ID atau @username diikuti alasan laporan","mem:help"),
}
READ_ACTIONS={
    "mem:rules":("circle","rules_cmd","mem:circle"),
    "mem:staff":("circle","staff_cmd","mem:circle"),
    "mem:events":("circle","events_cmd","mem:circle"),
    "mem:check":("member","check_cmd","mem:profile"),
    "mem:char":("roleplay","mycharacter_cmd","mem:rp"),
    "mem:claims":("roleplay","claims_cmd","mem:rp"),
    "mem:daily":("social","daily_cmd","mem:circle"),
    "mem:question":("social","question_cmd","mem:circle"),
    "mem:quote":("social","quote_cmd","mem:circle"),
    "mem:starter":("roleplay","starter_cmd","mem:rp"),
}

async def _directory(conn,offset=0,search="",scope="all"):
    offset=max(0,offset)
    pattern="%"+search.lstrip("@").replace("\\","\\\\").replace("%","\\%").replace("_","\\_")+"%"
    where="""FROM users u JOIN roles r ON u.role_id=r.id JOIN memberships m ON m.user_id=u.id
        WHERE m.status='Active' AND (u.display_name ILIKE $1 OR u.member_code ILIKE $1 OR COALESCE(u.username,'') ILIKE $1)"""
    query="SELECT u.id,u.member_code,u.display_name,u.username,r.name AS role_name "+where+" ORDER BY u.id LIMIT 7 OFFSET $2"
    rows=await conn.fetch(query,pattern,offset)
    if not rows and offset:
        total=await conn.fetchval("SELECT COUNT(*) "+where,pattern)
        offset=max(0,((int(total or 0)-1)//6)*6)
        rows=await conn.fetch(query,pattern,offset)
    buttons=[[(f"{i:02d} · {r['display_name'][:32]}",f"mem:member:{r['id']}:{scope}:{offset}")]
             for i,r in enumerate(rows[:6],offset+1)]
    nav=[]
    if offset:nav.append(("Sebelumnya",f"mem:list:{scope}:{max(0,offset-6)}"))
    if len(rows)>6:nav.append(("Berikutnya",f"mem:list:{scope}:{offset+6}"))
    if nav:buttons.append(nav)
    buttons.append([("Cari anggota","mem:form:find")])
    if scope=="search":buttons.append([("Semua anggota","mem:list:0")])
    text="<b>Anggota aktif</b>\n"+(f"Hasil: {html.escape(search)}\n" if scope=="search" else "")+("Nomor urut daftar, bukan Member ID." if rows else "Tidak ada hasil.")
    return text,back("mem:circle",buttons)


async def _directory_profile(conn,member_id,scope,offset):
    row=await conn.fetchrow("""SELECT u.member_code,u.display_name,u.username,r.name AS role_name
        FROM users u JOIN roles r ON u.role_id=r.id JOIN memberships m ON m.user_id=u.id
        WHERE u.id=$1 AND m.status='Active'""",member_id)
    kb=back(f"mem:list:{scope}:{offset}")
    if not row:return "Anggota tidak tersedia.",kb
    username=f"\n@{html.escape(row['username'])}" if row.get("username") else ""
    return (f"<b>{html.escape(row['display_name'])}</b>\n<code>{html.escape(row['member_code'])}</code> · {html.escape(row['role_name'])}"+username,kb)


HELP_ROWS=[
    ("Buku Panduan","mem:guide",("buku","panduan","tutorial","tutor","help")),
    ("Member Pass","mem:card",("kartu","id","pass","foto","profil")),
    ("Anggota","mem:list:0",("member","anggota","cari","directory")),
    ("Status saya","mem:check",("aktif","verifikasi","status","mute")),
    ("Peraturan","mem:rules",("aturan","rule","peraturan")),
    ("Agenda","mem:events",("event","agenda","acara")),
    ("Karakter","mem:rp_char",("roleplay","karakter","rp")),
    ("Saran","mem:form:suggest",("saran","bantuan","ide")),
    ("Keluhan","mem:form:complaint",("keluhan","lapor","aduan","bantuan")),
    ("Lapor anggota","mem:form:report",("report","lapor","anggota","aduan")),
    ("Status bantuan","mem:feedback",("lapor","keluhan","status","bantuan")),
]


def _help_search(value):
    words=value.casefold().split()
    rows=list(HELP_ROWS)
    if unsent_enabled():rows.append(("Unsent","mf:home",("menfess","anonim","unsent")))
    matches=[[(name,action)] for name,action,aliases in rows
             if all(word in (" ".join((name,*aliases))).casefold() for word in words)]
    return ("<b>Hasil bantuan</b>\n"+("Pilih fitur." if matches else "Tidak ada fitur yang cocok. Coba kata lain."),
            back("mem:help",matches+[[("Cari lagi","mem:form:help_find")]]))


async def member_callback(update,context):
    from bot.handlers import circle, member, roleplay, social, dashboard, moderation
    modules={"circle":circle,"member":member,"roleplay":roleplay,"social":social}
    q=update.callback_query
    if not q or db.POOL is None:
        return
    if not valid_panel(q,context):
        await q.answer("Buka /start lagi di PM untuk menu terbaru.",show_alert=True)
        return
    rec=await get_member_record(q.from_user.id)
    if not rec:
        await q.answer("Selesaikan verifikasi dahulu.",show_alert=True);return
    rec=dict(rec)
    action=q.data
    if context.user_data.get("unsent_draft"):
        context.user_data["unsent_draft"].pop("input",None)
        context.user_data["unsent_draft"].pop("previewed",None)
    recovery={"mem:home","mem:help","mem:guide","mem:check","mem:rules","mem:form:complaint","mem:confirm","mem:feedback","mem:form:help_find"}
    # Confirm is a recovery action only for a complaint; other writes require
    # a new live check immediately before executing the confirmed operation.
    pending=context.user_data.get("mem_awaiting",{})
    safe=(action in recovery or action.startswith("mem:feedback:") or action in {"mem:board:delete","mem:board:delete_confirm"}) and (action!="mem:confirm" or pending.get("kind")=="complaint")
    actual=None
    if not safe or action=="mem:home":
        rec,reason,actual=await refresh_member_access(context.bot,q.from_user,rec)
        if reason and not safe:
            await q.answer(registration_message(reason),show_alert=True);return
        if reason:
            rec={**rec,"status":"Restricted"}
    flow=flow_valid(context,"mem_awaiting",q.message.chat_id)
    if flow and flow.get("panel")!=q.message.message_id:
        context.user_data.pop("mem_awaiting",None);flow=None
    if action!="mem:confirm":
        context.user_data.pop("mem_awaiting",None)
        context.user_data.pop("admin_awaiting",None)
    await q.answer()
    text="Menu tidak tersedia.";kb=back()
    if action=="mem:home":
        text=home_text(rec);kb=member_home_keyboard(rec)
    elif action=="mem:board" or action.startswith("mem:board:"):
        text,kb=await christmas_board.action(q,context,action,flow)
        panel=await smart_render(q,context,text,kb)
        if panel and context.user_data.get("mem_awaiting",{}).get("kind") in christmas_board.BOARD_KINDS:
            context.user_data["mem_awaiting"]["panel"]=panel.message_id
        return
    elif action=="mem:christmas" or action.startswith("mem:christmas:"):
        text,kb=await christmas.action(q,context,action)
        panel=await smart_render(q,context,text,kb)
        if panel and context.user_data.get("mem_awaiting",{}).get("kind")=="christmas_photo":
            context.user_data["mem_awaiting"]["panel"]=panel.message_id
        return
    elif action=="mem:staff_panel":
        if (rec.get("hierarchy_level") or 6)>5 or rec["status"]!="Active" or (not is_owner(q.from_user.id) and (not actual or actual.status not in ("administrator","creator") or rec.get("role_name")=="Founder" and actual.status!="creator")):
            text="Akses staff tidak tersedia."
        else:
            async with db.POOL.acquire() as conn:
                text,kb=await dashboard.home_panel(conn,rec)
    elif action=="mem:profile":
        text=(f"<b>Profil</b>\n<b>{html.escape(rec['display_name'])}</b>\n"
              f"<code>{html.escape(rec['member_code'])}</code> · {html.escape(rec.get('role_name') or 'Member')}\n\n"
              f"Identitas kamu di Ruthless.\n{html.escape(rec.get('bio') if rec.get('bio') not in (None,'','-') else 'Bio belum diisi.')}")
        kb=back("mem:home",[[("Member Pass","mem:card")],[("Edit profil","mem:edit_profile"),("Status saya","mem:check")]])
    elif action=="mem:edit_profile":
        text="<b>Edit profil</b>\nNama, bio dan foto IC bisa diubah tanpa mengganti Member ID."
        kb=back("mem:profile",[[("Edit nama","mem:form:name"),("Edit bio","mem:form:bio")],
                               [("Foto IC","mem:photo"),("Reset foto","mem:photo_reset")]])
    elif action=="mem:photo":
        begin(context,"mem_awaiting","ic_photo",q)
        text="<b>Foto IC</b>\nKirim satu foto untuk Member Pass. Tidak dipublikasikan ke grup atau channel."
        kb=keyboard([],"mem:edit_profile")
    elif action=="mem:photo_reset":
        begin(context,"mem_awaiting","reset_photo",q)
        context.user_data["mem_awaiting"]["value"]="reset"
        text="Kembali menggunakan foto profil Telegram atau monogram jika tidak tersedia?"
        kb=keyboard([[("Reset","mem:confirm"),("Batal","mem:edit_profile")]])
    elif action=="mem:circle":
        text="<b>Circle</b>\nKenali anggota, cek agenda, atau ikut obrolan circle."
        kb=back("mem:home",[[("Anggota","mem:list:0"),("Peraturan","mem:rules")],
            [("Agenda","mem:events"),("Staff","mem:staff")],[("Interaksi","mem:social")]+([("Unsent","mf:home")] if unsent_enabled() else [])])
    elif action=="mem:social":
        text="<b>Interaksi</b>\nMulai obrolan dengan pertanyaan, quote atau kegiatan harian."
        kb=back("mem:circle",[[("Daily","mem:daily"),("Pertanyaan","mem:question")],[("Quote","mem:quote")]+([("Unsent","mf:home")] if unsent_enabled() else [])])
    elif action=="mem:rp":
        text="<b>Roleplay</b>\nBangun karakter dan cerita kamu.\nAtur face claim sebelum bermain."
        kb=back("mem:home",[[("Karakter","mem:rp_char"),("Face claim","mem:rp_fc")],[("Starter","mem:starter"),("Scene","mem:rp_scene")]])
    elif action=="mem:rp_char":
        text="<b>Karakter</b>\nLihat atau ubah identitas karakter kamu."
        kb=back("mem:rp",[[("Karakter saya","mem:char"),("Edit karakter","mem:form:character")]])
    elif action=="mem:rp_fc":
        text="<b>Face claim</b>\nCek daftar FC sebelum klaim; satu klaim aktif per member."
        kb=back("mem:rp",[[("Cari FC","mem:claims"),("Klaim FC","mem:form:claim")],[("Lepas FC","mem:unclaim")]])
    elif action=="mem:rp_scene":
        text="<b>Scene</b>\nDi grup RP gunakan /startscene untuk memulai, /joinscene untuk ikut dan /endscene untuk menutup. Ketik /scene untuk ide."
        kb=back("mem:rp")
    elif action=="mem:help":
        text="<b>Bantuan</b>\nSaran dan keluhan dikirim ke staff. Staff dapat melihat identitas pengirim."
        kb=back("mem:home",[[("Saran","mem:form:suggest"),("Keluhan","mem:form:complaint")],[("Status saya","mem:check"),("Status bantuan","mem:feedback")],[("Lapor anggota","mem:form:report"),("Peraturan","mem:rules")],[("Cari bantuan","mem:form:help_find"),("Buku Panduan","mem:guide")]])
    elif action=="mem:guide":
        from bot.utils.guides import send_manual
        ok=await send_manual(context.bot,chat_id=q.message.chat_id,actor_id=q.from_user.id,edition="member")
        text="Buku Panduan dikirim ke PM." if ok else "Buku Panduan belum bisa dikirim. Coba lagi nanti."
        kb=keyboard([[("Buku Panduan","mem:guide")]],"mem:help")
    elif action=="mem:feedback" or action.startswith("mem:feedback:"):
        try: offset=max(0,int(action.rsplit(":",1)[-1])) if action!="mem:feedback" else 0
        except ValueError: offset=0
        async with db.POOL.acquire() as conn:
            rows=await conn.fetch("SELECT id,kind,status FROM member_feedback WHERE telegram_id=$1 ORDER BY id DESC LIMIT 9 OFFSET $2",q.from_user.id,offset)
        text="<b>Bantuan saya</b>\n"+("\n".join(f"#{r['id']} · {html.escape(r['kind'])} · {html.escape(r['status'])}" for r in rows[:8]) or "Belum ada saran atau keluhan.")
        nav=[]
        if offset:nav.append(("Sebelumnya",f"mem:feedback:{max(0,offset-8)}"))
        if len(rows)>8:nav.append(("Berikutnya",f"mem:feedback:{offset+8}"))
        kb=back("mem:help",[nav] if nav else [])
    elif action=="mem:card":
        async with db.POOL.acquire() as conn:
            rec["char_name"]=await conn.fetchval("SELECT char_name FROM characters WHERE user_id=$1",rec["id"])
        avatar=await fetch_ic_photo_bytes(context,rec["telegram_id"])
        buf=await asyncio.to_thread(generate_member_card,member=rec,avatar_bytes=avatar)
        sent=await context.bot.send_photo(q.message.chat_id,buf,caption=f"Member Pass · {rec['member_code']}",reply_markup=back("mem:profile"))
        context.user_data["ui_panel_msg_id"]=sent.message_id
        context.user_data["ui_panel_chat_id"]=sent.chat_id
        try: await q.message.delete()
        except Exception: pass
        return
    elif action.startswith("mem:list:"):
        parts=action.split(":")
        scope=parts[2] if len(parts)==4 and parts[2] in {"search","all"} else "all"
        try: offset=max(0,int(parts[-1]))
        except ValueError: offset=0
        search=context.user_data.get("member_search","") if scope=="search" else ""
        if scope=="all":context.user_data.pop("member_search",None)
        async with db.POOL.acquire() as conn:
            text,kb=await _directory(conn,offset,search,scope)
    elif action.startswith("mem:member:"):
        try:
            _,_,member_id,scope,offset=action.split(":")
            if scope not in {"all","search"}:raise ValueError
            async with db.POOL.acquire() as conn:
                text,kb=await _directory_profile(conn,int(member_id),scope,max(0,int(offset)))
        except ValueError:
            text="Anggota tidak tersedia.";kb=back("mem:circle")
    elif action in READ_ACTIONS:
        mod,func,prev=READ_ACTIONS[action]
        text=await call_handler(getattr(modules[mod],func),update,context);kb=back(prev)
        if action=="mem:events":
            async with db.POOL.acquire() as conn:
                events=await conn.fetch("SELECT id,title FROM events WHERE event_time>=NOW() AND status='Scheduled' ORDER BY event_time LIMIT 6")
            kb=back(prev,[[("Hadir · "+r["title"][:18],f"mem:rsvp:{r['id']}"),("Batal hadir",f"mem:rsvp_cancel:{r['id']}")] for r in events])
    elif action.startswith("mem:rsvp:"):
        text=await call_handler(circle.attendance_cmd,update,context,[action.split(":")[-1]])
        kb=back("mem:events")
    elif action=="mem:form:confess":
        text="Confess pindah ke Unsent, channel khusus untuk menfess."
        kb=back("mem:social",[[("Buka Unsent","mf:home")]] if unsent_enabled() else [])
    elif action.startswith("mem:form:") and action.split(":")[-1] in FORMS:
        kind=action.split(":")[-1];label,prev=FORMS[kind]
        begin(context,"mem_awaiting",kind,q)
        text=f"<b>{label}</b>\nKetik di PM ini. Input berlaku 5 menit."
        kb=keyboard([[("Batal",prev)]])
    elif action.startswith("mem:rsvp_cancel:"):
        eid=int(action.split(":")[-1])
        text=await circle.cancel_attendance(eid,rec["id"]);kb=back("mem:events")
    elif action=="mem:unclaim":
        begin(context,"mem_awaiting","unclaim",q)
        context.user_data["mem_awaiting"]["value"]="lepas"
        text="Lepas face claim milikmu?";kb=keyboard([[("Konfirmasi","mem:confirm"),("Batal","mem:rp")]])
    elif action=="mem:confirm" and flow and "value" in flow:
        kind=flow["kind"];val=flow["value"]
        context.user_data.pop("mem_awaiting",None)
        if rec["status"]!="Active" and kind!="complaint":
            text="Aksi tidak tersedia karena status keanggotaan."
        elif kind=="reset_photo":
            async with db.POOL.acquire() as conn:
                await conn.execute("UPDATE users SET ic_photo_file_id=NULL WHERE id=$1",rec["id"])
            text="Foto IC direset.";kb=back("mem:edit_profile")
        elif kind in ("name","bio"):
            field="display_name" if kind=="name" else "bio"
            async with db.POOL.acquire() as conn:
                if kind=="name":
                    await conn.execute("UPDATE users SET display_name=$1 WHERE id=$2",val,rec["id"])
                else:
                    await conn.execute("UPDATE users SET bio=$1 WHERE id=$2",val,rec["id"])
            text="Profil diperbarui.";kb=back("mem:profile")
        else:
            handlers={"character":roleplay.character_cmd,"claim":roleplay.claim_cmd,"unclaim":roleplay.unclaim_cmd,
                "suggest":circle.suggest_cmd,"complaint":circle.complaint_cmd,"confess":social.confess_cmd,"report":moderation.report_cmd}
            if kind in handlers:
                text=await call_handler(handlers[kind],update,context,val.split() if kind=="report" else [val] if kind!="unclaim" else [])
                kb=back(FORMS.get(kind,("","mem:rp"))[1])
    panel=await smart_render(q,context,text,kb)
    if panel and context.user_data.get("mem_awaiting"):
        context.user_data["mem_awaiting"]["panel"]=panel.message_id

async def handle_member_interactive_input(update,context):
    if not update.message or not update.effective_chat or update.effective_chat.type!="private":
        return False
    flow=flow_valid(context,"mem_awaiting",update.effective_chat.id)
    if not flow or "value" in flow: return False
    if flow.get("panel")!=context.user_data.get("ui_panel_msg_id") or context.user_data.get("ui_panel_chat_id")!=update.effective_chat.id:
        context.user_data.pop("mem_awaiting",None);return False
    rec=await get_member_record(update.effective_user.id)
    kind=flow["kind"]
    if not rec:
        context.user_data.pop("mem_awaiting",None);return False
    if kind=="christmas_photo":
        return await christmas.handle_upload(update,context,flow)
    if kind in christmas_board.BOARD_KINDS:
        return await christmas_board.handle_input(update,context,flow)
    if kind not in ("complaint","help_find"):
        rec,reason,_=await refresh_member_access(context.bot,update.effective_user,rec)
        if reason:
            context.user_data.pop("mem_awaiting",None)
            await update.message.reply_text(registration_message(reason))
            return True
    if kind=="ic_photo":
        msg=update.message
        if not msg.photo or msg.media_group_id or (msg.photo[-1].file_size or 0)>10*1024*1024:
            await msg.reply_text("Kirim satu foto Telegram, maksimal 10 MB.")
            return True
        async with db.POOL.acquire() as conn:
            await conn.execute("UPDATE users SET ic_photo_file_id=$1 WHERE id=$2",msg.photo[-1].file_id,rec["id"])
        context.user_data.pop("mem_awaiting",None)
        await edit_tracked_panel(context,msg,"Foto IC disimpan. Member Pass siap dibuat.",back("mem:profile",[[("Member Pass","mem:card")]]))
        return True
    if not update.message.text:return False
    val=(update.message.text or "").strip()
    cap={"name":64,"bio":250,"character":350,"claim":64,"suggest":600,"complaint":600,"confess":600,"find":64,"help_find":64,"report":600}.get(kind,0)
    if not val or len(val)>cap:
        await update.message.reply_text(f"Isi 1–{cap} karakter atau pilih Batal di panel.")
        return True
    if kind=="report" and len(val.split(maxsplit=1))!=2:
        await update.message.reply_text("Isi Member ID atau @username, spasi, lalu alasan laporan. Contoh: RTH-0001 spam.")
        return True
    if kind=="help_find":
        context.user_data.pop("mem_awaiting",None)
        text,kb=_help_search(val)
        await edit_tracked_panel(context,update.message,text,kb)
        return True
    if kind=="find":
        context.user_data.pop("mem_awaiting",None)
        context.user_data["member_search"]=val
        async with db.POOL.acquire() as conn:
            text,kb=await _directory(conn,0,val,"search")
        await edit_tracked_panel(context,update.message,text,kb)
        return True
    flow["value"]=val
    await edit_tracked_panel(context,update.message,"<b>Konfirmasi</b>\n"+html.escape(val),keyboard([[("Simpan / kirim","mem:confirm"),("Batal",FORMS[kind][1])]]))
    flow["panel"]=context.user_data.get("ui_panel_msg_id")
    return True
