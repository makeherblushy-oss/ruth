import html
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.dashboard import get_dynamic_setting
from bot.utils.card_generator import generate_member_card
from bot.utils.permissions import get_member_record
from bot.utils.ui_helper import edit_tracked_panel, smart_render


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

def member_home_keyboard(rec=None):
    rows=[[("Profil","mem:profile"),("Circle","mem:circle")],
          [("Roleplay","mem:rp"),("Bantuan","mem:help")]]
    if rec and (rec.get("hierarchy_level") or 6)<=5 and rec.get("status")=="Active":
        rows.append([("Panel staff","mem:staff_panel")])
    return keyboard(rows)

def home_text(rec):
    return (f"<b>{html.escape(settings.circle_name)}</b>\n"
            f"{html.escape(rec['display_name'])} · <code>{rec['member_code']}</code>\n"
            f"{html.escape(rec['role_name'] or 'Member')} · {html.escape(rec['status'])}")

def back(action="mem:home",rows=()):
    return keyboard(list(rows),action)

FORMS={
    "name":("Nama baru (maks 64 karakter)","mem:profile"),
    "bio":("Bio baru (maks 250 karakter)","mem:profile"),
    "character":("Nama karakter | Bio singkat","mem:rp"),
    "claim":("Nama face claim","mem:rp"),
    "suggest":("Saran untuk staff","mem:help"),
    "complaint":("Keluhan untuk staff","mem:help"),
    "confess":("Pesan anonim bagi member lain. Staff dapat mengetahui identitas pengirim.","mem:help"),
    "find":("Nama, @username atau Member ID","mem:circle"),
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

async def _directory(conn,offset=0,search=""):
    pattern="%"+search.lstrip("@")+"%"
    rows=await conn.fetch("""SELECT u.member_code,u.display_name,u.username,r.name AS role_name
        FROM users u JOIN roles r ON u.role_id=r.id JOIN memberships m ON m.user_id=u.id
        WHERE m.status='Active' AND (u.display_name ILIKE $1 OR u.member_code ILIKE $1 OR COALESCE(u.username,'') ILIKE $1)
        ORDER BY u.id LIMIT 7 OFFSET $2""",pattern,offset)
    lines=[f"<code>{r['member_code']}</code> · {html.escape(r['display_name'])}" for r in rows[:6]]
    btn=[]
    if offset:btn.append(("Sebelumnya",f"mem:list:{max(0,offset-6)}"))
    if len(rows)>6:btn.append(("Berikutnya",f"mem:list:{offset+6}"))
    buttons=[btn] if btn else []
    buttons.append([("Cari anggota","mem:form:find")])
    return "<b>Anggota</b>\n"+("\n".join(lines) or "Tidak ada hasil."),back("mem:circle",buttons)

async def member_callback(update,context):
    from bot.handlers import circle, member, roleplay, social, dashboard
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
    recovery={"mem:home","mem:profile","mem:help","mem:check","mem:rules","mem:form:complaint","mem:confirm","mem:feedback"}
    if rec["status"]!="Active" and action not in recovery:
        await q.answer("Akses circle terbatas. Cek status atau hubungi staff.",show_alert=True);return
    flow=flow_valid(context,"mem_awaiting",q.message.chat_id)
    if action!="mem:confirm":
        context.user_data.pop("mem_awaiting",None)
        context.user_data.pop("admin_awaiting",None)
    await q.answer()
    text="Menu tidak tersedia.";kb=back()
    if action=="mem:home":
        text=home_text(rec);kb=member_home_keyboard(rec)
    elif action=="mem:staff_panel":
        if (rec.get("hierarchy_level") or 6)>5 or rec["status"]!="Active":
            text="Akses staff tidak tersedia."
        else:
            async with db.POOL.acquire() as conn:
                text=await dashboard._render_home_text(conn)
            kb=dashboard.build_dashboard_home_keyboard(rec)
    elif action=="mem:profile":
        text=home_text(rec)+"\n"+html.escape(rec.get("bio") or "Bio belum diisi")
        kb=back("mem:home",[[("Edit nama","mem:form:name"),("Edit bio","mem:form:bio")],
            [("Kartu member","mem:card"),("Status saya","mem:check")]])
    elif action=="mem:circle":
        text="<b>Circle</b>\nKenali anggota dan agenda."
        kb=back("mem:home",[[("Anggota","mem:list:0"),("Peraturan","mem:rules")],
            [("Agenda","mem:events"),("Staff","mem:staff")],[("Interaksi","mem:social")]])
    elif action=="mem:social":
        text="<b>Interaksi</b>"
        kb=back("mem:circle",[[("Daily","mem:daily"),("Pertanyaan","mem:question")],[("Quote","mem:quote"),("Confess","mem:form:confess")]])
    elif action=="mem:rp":
        text="<b>Roleplay</b>\nKarakter, face claim dan ide scene."
        kb=back("mem:home",[[("Karakter","mem:char"),("Edit karakter","mem:form:character")],
            [("Cari FC","mem:claims"),("Klaim FC","mem:form:claim")],[("Lepas FC","mem:unclaim"),("Starter","mem:starter")]])
    elif action=="mem:help":
        text="<b>Bantuan</b>\nSaran dan keluhan dikirim ke staff. Staff dapat melihat identitas pengirim."
        kb=back("mem:home",[[("Saran","mem:form:suggest"),("Keluhan","mem:form:complaint")],[("Status saya","mem:check"),("Status bantuan","mem:feedback")],[("Peraturan","mem:rules")]])
    elif action=="mem:feedback":
        async with db.POOL.acquire() as conn:
            rows=await conn.fetch("SELECT id,kind,status FROM member_feedback WHERE telegram_id=$1 ORDER BY id DESC LIMIT 8",q.from_user.id)
        text="<b>Bantuan saya</b>\n"+("\n".join(f"#{r['id']} · {r['kind']} · {r['status']}" for r in rows) or "Belum ada saran atau keluhan.")
        kb=back("mem:help")
    elif action=="mem:card":
        async with db.POOL.acquire() as conn:
            rec["char_name"]=await conn.fetchval("SELECT char_name FROM characters WHERE user_id=$1",rec["id"])
        avatar=await fetch_telegram_avatar_bytes(context,rec["telegram_id"])
        buf=generate_member_card(member=rec,avatar_bytes=avatar)
        sent=await context.bot.send_photo(q.message.chat_id,buf,caption=f"Member ID · {rec['member_code']}",reply_markup=back("mem:profile"))
        context.user_data["ui_panel_msg_id"]=sent.message_id
        context.user_data["ui_panel_chat_id"]=sent.chat_id
        try: await q.message.delete()
        except Exception: pass
        return
    elif action.startswith("mem:list:"):
        try: offset=max(0,int(action.split(":")[-1]))
        except ValueError: offset=0
        async with db.POOL.acquire() as conn:
            text,kb=await _directory(conn,offset,context.user_data.get("member_search","") if offset else "")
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
    elif action.startswith("mem:form:") and action.split(":")[-1] in FORMS:
        kind=action.split(":")[-1];label,prev=FORMS[kind]
        begin(context,"mem_awaiting",kind,q)
        text=f"<b>{label}</b>\nKetik di PM ini. Input berlaku 5 menit."
        kb=keyboard([[("Batal",prev)]])
    elif action.startswith("mem:rsvp_cancel:"):
        eid=int(action.split(":")[-1])
        async with db.POOL.acquire() as conn:
            result=await conn.execute("""DELETE FROM attendance a USING events e
                WHERE e.id=a.event_id AND e.id=$1 AND a.user_id=$2 AND e.event_time>=NOW() AND e.status='Scheduled'""",eid,rec["id"])
        text="RSVP dibatalkan." if result!="DELETE 0" else "Tidak ada RSVP aktif.";kb=back("mem:events")
    elif action=="mem:unclaim":
        begin(context,"mem_awaiting","unclaim",q)
        context.user_data["mem_awaiting"]["value"]="lepas"
        text="Lepas face claim milikmu?";kb=keyboard([[("Konfirmasi","mem:confirm"),("Batal","mem:rp")]])
    elif action=="mem:confirm" and flow and "value" in flow:
        kind=flow["kind"];val=flow["value"]
        context.user_data.pop("mem_awaiting",None)
        if rec["status"]!="Active" and kind!="complaint":
            text="Aksi tidak tersedia karena status keanggotaan."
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
                "suggest":circle.suggest_cmd,"complaint":circle.complaint_cmd,"confess":social.confess_cmd}
            if kind in handlers:
                text=await call_handler(handlers[kind],update,context,[val] if kind!="unclaim" else [])
                kb=back(FORMS.get(kind,("","mem:rp"))[1])
    await smart_render(q,context,text,kb)

async def handle_member_interactive_input(update,context):
    if not update.message or not update.effective_chat or update.effective_chat.type!="private":
        return False
    flow=flow_valid(context,"mem_awaiting",update.effective_chat.id)
    if not flow or "value" in flow: return False
    rec=await get_member_record(update.effective_user.id)
    kind=flow["kind"]
    if not rec or (rec["status"]!="Active" and kind!="complaint"):
        context.user_data.pop("mem_awaiting",None);return False
    val=(update.message.text or "").strip()
    cap={"name":64,"bio":250,"character":350,"claim":64,"suggest":600,"complaint":600,"confess":600,"find":64}.get(kind,0)
    if not val or len(val)>cap:
        await update.message.reply_text(f"Isi 1–{cap} karakter atau pilih Batal di panel.")
        return True
    if kind=="find":
        context.user_data.pop("mem_awaiting",None)
        context.user_data["member_search"]=val
        async with db.POOL.acquire() as conn:
            text,kb=await _directory(conn,0,val)
        await edit_tracked_panel(context,update.message,text,kb)
        return True
    flow["value"]=val
    await edit_tracked_panel(context,update.message,"<b>Konfirmasi</b>\n"+html.escape(val),keyboard([[("Simpan / kirim","mem:confirm"),("Batal",FORMS[kind][1])]]))
    return True
