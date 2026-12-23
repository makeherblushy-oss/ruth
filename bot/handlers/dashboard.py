import html
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.utils.permissions import get_member_record, is_owner, log_moderation_action, require_role
from bot.utils.ui_helper import edit_tracked_panel, smart_render

DYNAMIC_CONFIG_DEFAULTS: dict[str, str] = {
    "filter_enabled": "on",
    "filter_min_level": "1",
    "filter_auto_delete": "on",
    "filter_notify_admin": "on",
    "anti_link": "on",
    "verification_gate": "on",
    "auto_daily": "on",
    "auto_backup": "on",
    "inactive_days_limit": "14",
}


async def get_dynamic_setting(conn, key: str) -> str:
    val = await conn.fetchval("SELECT value FROM bot_settings WHERE key = $1", key)
    if val is not None:
        return val
    return DYNAMIC_CONFIG_DEFAULTS.get(key, "")


async def set_dynamic_setting(conn, key: str, value: str) -> None:
    await conn.execute(
        """
        INSERT INTO bot_settings (key, value, updated_at)
        VALUES ($1, $2, NOW())
        ON CONFLICT (key) DO UPDATE
        SET value = EXCLUDED.value, updated_at = NOW()
        """,
        key,
        value,
    )


from bot.utils.panel_flow import keyboard,valid_panel,begin,flow_valid,call_handler
from bot.moderation_service import can_target,can_assign,change_restriction,can_manage_mute
from bot.lifecycle import ensure_registered,present,registration_block_reason
from datetime import datetime
from zoneinfo import ZoneInfo

def level_of(actor,rec):
    return 1 if is_owner(actor.id) else ((rec or {}).get("hierarchy_level") or 6)

def build_dashboard_home_keyboard(rec=None,priority=None):
    rows=[]
    if priority:rows.append([priority])
    rows.extend([[("Moderasi","dash:moderation"),("Anggota","dash:members")],
        [("Agenda & Info","dash:agenda"),("Sistem","dash:system")]])
    return keyboard(rows,"mem:home")

def back_keyboard(extra_rows=None):
    rows=list(extra_rows or [])
    rows.append([InlineKeyboardButton("Kembali",callback_data="dash:home")])
    return InlineKeyboardMarkup(rows)

async def home_panel(conn,rec=None):
    reports=await conn.fetchval("SELECT count(*) FROM reports WHERE status='Open'")
    sanctions=await conn.fetchval("SELECT count(*) FROM memberships WHERE status IN ('Restricted','Banned')")
    feedback=await conn.fetchval("SELECT count(*) FROM member_feedback WHERE status='Open'")
    name=html.escape((rec or {}).get("display_name") or "Staff")
    priority=(f"Tinjau {reports} laporan","dash:reports") if reports else ((f"Tinjau {feedback} bantuan","dash:feedback") if feedback else ((f"Cek {sanctions} sanksi","dash:list:1:0") if sanctions else None))
    text=(f"<b>{html.escape(settings.circle_name)} / STAFF</b>\n{name}\n\n"
          f"<b>{reports} laporan terbuka</b>\n{sanctions} sanksi tercatat · {feedback} bantuan terbuka"
          +("\nTidak ada laporan atau bantuan terbuka." if not reports and not feedback else ""))
    return text,build_dashboard_home_keyboard(rec,priority)

async def _render_home_text(conn):
    return (await home_panel(conn))[0]

@require_role("Moderator")
async def dashboard_cmd(update,context):
    if not update.message or db.POOL is None: return
    if update.effective_chat.type!="private":
        me=await context.bot.get_me()
        await update.message.reply_text("Panel staff ada di PM.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Buka Ruthless",url=f"https://t.me/{me.username}?start=hub")]]))
        return
    context.user_data.pop("admin_awaiting",None);context.user_data.pop("mem_awaiting",None)
    if context.user_data.get("unsent_draft"):context.user_data["unsent_draft"].pop("input",None)
    async with db.POOL.acquire() as conn:text,kb=await home_panel(conn,context.user_data.get("member"))
    sent=await update.message.reply_text(text,reply_markup=kb,parse_mode="HTML")
    context.user_data["ui_panel_msg_id"]=sent.message_id;context.user_data["ui_panel_chat_id"]=sent.chat_id

async def _list_members(conn,offset=0,search="",restricted=False):
    rows=await conn.fetch("""SELECT u.id,u.member_code,u.display_name,COALESCE(m.status,'Inactive') AS status
        FROM users u LEFT JOIN memberships m ON u.id=m.user_id
        WHERE (u.member_code ILIKE $1 OR u.display_name ILIKE $1 OR COALESCE(u.username,'') ILIKE $1)
        AND ($2::boolean=false OR m.status IN ('Restricted','Banned'))
        ORDER BY u.id LIMIT 7 OFFSET $3""","%"+search.lstrip("@")+"%",restricted,offset)
    btn=[[((r["member_code"] or "?")+" · "+r["display_name"][:24],f"dash:person:{r['id']}")] for r in rows[:6]]
    pages=[]
    if offset:pages.append(("Sebelumnya",f"dash:list:{int(restricted)}:{max(0,offset-6)}"))
    if len(rows)>6:pages.append(("Berikutnya",f"dash:list:{int(restricted)}:{offset+6}"))
    if pages:btn.append(pages)
    btn.append([("Cari anggota","dash:form:search")])
    return f"<b>{'Sanksi aktif / tercatat' if restricted else 'Anggota'}</b>\n"+("Pilih anggota." if rows else "Tidak ada hasil."),keyboard(btn,"dash:moderation" if restricted else "dash:members")

async def _person(conn,uid):
    row=await conn.fetchrow("""SELECT u.id,u.telegram_id,u.member_code,u.display_name,COALESCE(m.status,'Inactive') AS status,r.name AS role_name,r.hierarchy_level
        FROM users u LEFT JOIN roles r ON r.id=u.role_id LEFT JOIN memberships m ON m.user_id=u.id WHERE u.id=$1""",uid)
    return dict(row) if row else None

def _actions(person,actor,rec,allow_mute=False):
    rows=[]
    if can_target(actor,rec,person):
        rows.append([("Warn","dash:act:warn:"+str(person["id"])),("Unwarn","dash:act:unwarn:"+str(person["id"]))])
        if allow_mute:
            rows.append([("Mute","dash:act:mute:"+str(person["id"])),("Unmute","dash:act:unmute:"+str(person["id"]))])
    if can_target(actor,rec,person,min_level=4):
        rows.append([("Ban","dash:act:ban:"+str(person["id"])),("Unban","dash:act:unban:"+str(person["id"]))])
        rows.append([("Kick","dash:act:kick:"+str(person["id"]))])
    if can_target(actor,rec,person,min_level=3):
        rows.append([("Ubah role","dash:roles:"+str(person["id"]))])
    return rows

async def _person_panel(context,uid,actor,rec,more=False):
    async with db.POOL.acquire() as conn: person=await _person(conn,uid)
    if not person:return "Anggota tidak ditemukan.",keyboard([],"dash:members")
    try:
        status=(await context.bot.get_chat_member(settings.main_group_id,person["telegram_id"])).status
    except Exception: status="Belum dapat dicek"
    text=(f"<b>{html.escape(person['display_name'])}</b> · <code>{person['member_code']}</code>\n"
        f"Role: {html.escape(person['role_name'] or 'Member')}\nCircle: {person['status']}\nTelegram: {html.escape(status)}")
    allowed=await can_manage_mute(context.bot,actor.id)
    all_rows=_actions(person,actor,rec,allowed)
    if more:return text,keyboard(all_rows,f"dash:person:{uid}")
    primary=[]
    if can_target(actor,rec,person):
        if allowed and status=="restricted":primary.append([("Pulihkan akses",f"dash:act:unmute:{uid}")])
        elif allowed and status=="member":primary.append([("Mute",f"dash:act:mute:{uid}")])
        primary.append([("Warn",f"dash:act:warn:{uid}")])
    if all_rows:primary.append([("Lainnya",f"dash:person_more:{uid}")])
    return text,keyboard(primary,"dash:members")

FORM_CAPS={"search":64,"import":1500,"addword":128,"delword":128,"importwords":2000,"event":600,
    "announce":1000,"broadcast":1000,"welcome":1000,"bye":1000,"rules":2000,"config":120,"reason":500}
FORM_LABELS={"search":"Nama, @username atau Member ID","import":"Paste Telegram ID anggota, dipisah spasi, baris atau koma (maks 50).",
    "addword":"Kata terlarang lalu level 1–4","delword":"Kata yang akan dihapus","importwords":"Daftar kata, pisahkan koma",
    "event":"Tanggal/waktu WIB (YYYY-MM-DD HH:MM) | Judul | Deskripsi","announce":"Judul | Isi pengumuman",
    "broadcast":"Isi pesan massal (hanya anggota aktif)","welcome":"Teks welcome","bye":"Teks bye","rules":"Isi peraturan",
    "config":"Key | Value","reason":"Alasan tindakan"}
FORM_LEVELS={"search":5,"import":1,"addword":4,"delword":4,"importwords":4,"event":4,"announce":4,
    "broadcast":3,"welcome":4,"bye":4,"rules":3,"config":4,"reason":5}

async def _import_check(context,ids):
    results=[]
    for tg_id in ids:
        try:
            member=await context.bot.get_chat_member(settings.main_group_id,tg_id)
            if not member.user.is_bot and not await registration_block_reason(member,tg_id):
                results.append((tg_id,member.user.full_name))
        except Exception:pass
    return results

async def dashboard_callback(update,context):
    from bot.handlers import moderation,utility,filter_system,circle,greetings
    q=update.callback_query
    if not q or db.POOL is None:return
    if not valid_panel(q,context):
        await q.answer("Buka /dashboard lagi di PM.",show_alert=True);return
    actor=q.from_user
    original=await get_member_record(actor.id)
    rec=dict(original) if original else {}
    lev=level_of(actor,rec)
    if not is_owner(actor.id) and (lev>5 or rec.get("status")!="Active"):
        await q.answer("Akses staff ditolak.",show_alert=True);return
    action=q.data
    if context.user_data.get("unsent_draft"):context.user_data["unsent_draft"].pop("input",None)
    flow=flow_valid(context,"admin_awaiting",q.message.chat_id)
    if action not in ("dash:confirm",):
        context.user_data.pop("admin_awaiting",None)
        context.user_data.pop("mem_awaiting",None)
    await q.answer()
    text="Menu tidak tersedia.";kb=keyboard([],"dash:home")
    if action in ("dash:home","dash:cancel_input"):
        async with db.POOL.acquire() as conn:text,kb=await home_panel(conn,rec)
    elif action=="dash:moderation":
        text="<b>Moderasi</b>\nTangani laporan dan pelanggaran.\nCek status Telegram sebelum melakukan aksi."
        kb=keyboard([[("Laporan","dash:reports"),("Sanksi aktif","dash:list:1:0")],
            [("Cari anggota","dash:form:search"),("Filter","dash:filter")],[("Saran & keluhan","dash:feedback")]],"dash:home")
    elif action=="dash:members":
        text="<b>Anggota</b>\nData anggota dan akses circle.\nMember lama bisa didata di sini."
        rows=[[("Daftar anggota","dash:list:0:0"),("Cari","dash:form:search")]]
        if lev<=4:rows.append([("Pendataan grup","dash:attendance_campaign")])
        if is_owner(actor.id):rows.append([("Import ID Telegram","dash:form:import")])
        kb=keyboard(rows,"dash:home")
    elif action.startswith("dash:list:"):
        try: _,_,r,p=action.split(":");offset=max(0,int(p));restricted=bool(int(r))
        except ValueError: offset=0;restricted=False
        async with db.POOL.acquire() as conn:text,kb=await _list_members(conn,offset,context.user_data.get("staff_search","") if offset else "",restricted)
    elif action.startswith(("dash:person:","dash:person_more:")):
        try:uid=int(action.split(":")[-1])
        except ValueError:return
        text,kb=await _person_panel(context,uid,actor,rec,more=action.startswith("dash:person_more:"))
    elif action.startswith("dash:act:"):
        try:_,_,act,uid=action.split(":");uid=int(uid)
        except ValueError:return
        async with db.POOL.acquire() as conn:target=await _person(conn,uid)
        if act in ("mute","unmute") and not await can_manage_mute(context.bot,actor.id):
            await smart_render(q,context,"Mute & unmute khusus operator dan pemilik grup.",keyboard([],"dash:members"));return
        if act not in ("warn","unwarn","mute","unmute","ban","unban","kick") or not can_target(actor,rec,target,min_level=4 if act in ("ban","unban","kick") else 5):
            text="Aksi tidak diizinkan."
        else:
            begin(context,"admin_awaiting","action",q)
            f=context.user_data["admin_awaiting"];f.update(act=act,uid=uid)
            label=f"{'Pulihkan akses' if act=='unmute' else act.upper()} · {target['member_code']} ({target['display_name']})"
            if act in ("mute","warn","ban","kick"):
                f["kind"]="reason"
                text=f"<b>{html.escape(label)}</b>\nKetik {'durasi (contoh 30m) dan ' if act=='mute' else ''}alasan di PM."
                kb=keyboard([[("Batal",f"dash:person:{uid}")]])
            else:
                f["value"]=""
                text=f"<b>Konfirmasi {html.escape(label)}</b>\nGrup utama · pastikan target benar."
                kb=keyboard([[("Konfirmasi","dash:confirm"),("Batal",f"dash:person:{uid}")]])
    elif action.startswith("dash:roles:") and lev<=3:
        uid=int(action.split(":")[-1])
        async with db.POOL.acquire() as conn:target=await _person(conn,uid)
        from bot.utils.permissions import ROLE_LEVELS
        if not target or not can_target(actor,rec,target,min_level=3):
            text="Target tidak valid."
        else:
            text=f"<b>Role {target['member_code']}</b>"
            kb=keyboard([[(role,f"dash:role:{uid}:{idx}")] for role,idx in ROLE_LEVELS.items() if can_assign(actor,rec,target,idx)],f"dash:person:{uid}")
    elif action.startswith("dash:role:") and lev<=3:
        _,_,uid,idx=action.split(":");uid=int(uid);idx=int(idx)
        from bot.utils.permissions import ROLE_LEVELS
        role=next((r for r,i in ROLE_LEVELS.items() if i==idx),None)
        async with db.POOL.acquire() as conn:target=await _person(conn,uid)
        if role and can_assign(actor,rec,target,idx):
            begin(context,"admin_awaiting","role",q)
            context.user_data["admin_awaiting"].update(uid=uid,value=role)
            text=f"<b>Konfirmasi role</b>\n{target['member_code']} → {role}"
            kb=keyboard([[("Konfirmasi","dash:confirm"),("Batal",f"dash:person:{uid}")]])
    elif action=="dash:feedback":
        async with db.POOL.acquire() as conn: rows=await conn.fetch("SELECT id,kind FROM member_feedback WHERE status='Open' ORDER BY id LIMIT 8")
        text="<b>Saran & keluhan</b>\n"+("Pilih kasus." if rows else "Tidak ada kasus terbuka.")
        kb=keyboard([[(f"#{r['id']} · {r['kind']}",f"dash:feedback_detail:{r['id']}")] for r in rows],"dash:moderation")
    elif action.startswith("dash:feedback_detail:"):
        fid=int(action.split(":")[-1])
        async with db.POOL.acquire() as conn: row=await conn.fetchrow("SELECT * FROM member_feedback WHERE id=$1",fid)
        if row:
            text=f"<b>#{fid} · {row['kind']}</b>\nPengirim: <code>{row['telegram_id']}</code>\n{html.escape(row['body'])}\nStatus: {row['status']}"
            kb=keyboard([[("Tandai selesai",f"dash:feedback_close:{fid}")]] if row["status"]=="Open" else [],"dash:feedback")
    elif action.startswith("dash:feedback_close:"):
        fid=int(action.split(":")[-1]);begin(context,"admin_awaiting","close_feedback",q)
        context.user_data["admin_awaiting"].update(value="close",fid=fid)
        text=f"Tandai kasus #{fid} selesai?";kb=keyboard([[("Konfirmasi","dash:confirm"),("Batal","dash:feedback")]])
    elif action=="dash:reports":
        async with db.POOL.acquire() as conn:
            rows=await conn.fetch("SELECT id,reported_id,reason FROM reports WHERE status='Open' ORDER BY id LIMIT 8")
        text="<b>Laporan terbuka</b>\n"+("Pilih kasus untuk review." if rows else "Tidak ada laporan.")
        kb=keyboard([[(f"#{r['id']} · {r['reason'][:24]}",f"dash:report:{r['id']}")] for r in rows],"dash:moderation")
    elif action.startswith("dash:report:"):
        rid=int(action.split(":")[-1])
        async with db.POOL.acquire() as conn:report=await conn.fetchrow("SELECT * FROM reports WHERE id=$1",rid)
        if report and report["status"]=="Open":
            text=f"<b>Report #{rid}</b>\nTarget: <code>{report['reported_id']}</code>\n{html.escape(report['reason'])}"
            buttons=[("Warn","dash:case:warn:"+str(rid))]
            if await can_manage_mute(context.bot,actor.id):buttons.append(("Mute","dash:case:mute:"+str(rid)))
            kb=keyboard([buttons,[("Tutup","dash:case:dismiss:"+str(rid))]],"dash:reports")
        else:text="Laporan sudah ditangani."
    elif action.startswith("dash:case:"):
        _,_,decision,rid=action.split(":");rid=int(rid)
        if decision=="mute" and not await can_manage_mute(context.bot,actor.id):
            await smart_render(q,context,"Mute khusus operator dan pemilik grup.",keyboard([],"dash:reports"));return
        if decision in ("warn","mute","dismiss"):
            begin(context,"admin_awaiting","case",q)
            context.user_data["admin_awaiting"].update(rid=rid,value=decision)
            text=f"Konfirmasi {decision} pada laporan #{rid}?"
            kb=keyboard([[("Konfirmasi","dash:confirm"),("Batal",f"dash:report:{rid}")]])
    elif action=="dash:filter":
        text=await call_handler(filter_system.filterstatus_cmd,update,context)
        rows=[[("Daftar kata","dash:wordlist")]]
        if lev<=4:rows += [[("Tambah","dash:form:addword"),("Hapus","dash:form:delword")],
            [("Import kata","dash:form:importwords"),("Pengaturan","dash:filter_toggles")]]
        kb=keyboard(rows,"dash:moderation")
    elif action=="dash:wordlist":
        text=await call_handler(filter_system.wordlist_cmd,update,context);kb=keyboard([],"dash:filter")
    elif action=="dash:filter_toggles" and lev<=4:
        async with db.POOL.acquire() as conn:
            keys=[("Filter","filter_enabled"),("Anti-link","anti_link"),("Auto-delete","filter_auto_delete"),("Notify staff","filter_notify_admin")]
            rows=[[(f"{label}: {(await get_dynamic_setting(conn,key)).upper()}",f"dash:toggle:{key}")] for label,key in keys]
        text="<b>Pengaturan filter</b>";kb=keyboard(rows,"dash:filter")
    elif action.startswith("dash:toggle:") and lev<=4:
        key=action.split(":")[-1]
        if key in ("filter_enabled","anti_link","filter_auto_delete","filter_notify_admin","verification_gate","auto_daily","auto_backup"):
            if key=="auto_backup" and not is_owner(actor.id): text="Khusus owner."
            else:
                async with db.POOL.acquire() as conn:
                    current=await get_dynamic_setting(conn,key);new="off" if current=="on" else "on"
                begin(context,"admin_awaiting","toggle",q);context.user_data["admin_awaiting"].update(key=key,value=new)
                text=f"Konfirmasi {key}: {current} → {new}";kb=keyboard([[("Konfirmasi","dash:confirm"),("Batal","dash:system")]])
    elif action=="dash:agenda":
        text="<b>Agenda & info</b>\nAtur kegiatan dan kabar circle.\nEvent terjadwal muncul di Agenda."
        rows=[[("Agenda","dash:events"),("Pengumuman","dash:announcements")]]
        if lev<=4: rows += [[("Buat event","dash:form:event"),("Tulis pengumuman","dash:form:announce")]]
        if lev<=3:rows.append([("Broadcast","dash:form:broadcast")])
        kb=keyboard(rows,"dash:home")
    elif action=="dash:events":
        async with db.POOL.acquire() as conn:
            rows=await conn.fetch("SELECT id,title,event_time,status FROM events WHERE event_time>=NOW() ORDER BY event_time LIMIT 8")
        text="<b>Agenda</b>\n"+("\n".join(f"#{r['id']} · {html.escape(r['title'])} · {r['status']}" for r in rows) or "Belum ada agenda.")
        kb=keyboard([[(r["title"][:32],f"dash:event:{r['id']}")] for r in rows],"dash:agenda")
    elif action.startswith("dash:event:"):
        eid=int(action.split(":")[-1])
        async with db.POOL.acquire() as conn: ev=await conn.fetchrow("SELECT id,title,event_time,status,description FROM events WHERE id=$1",eid)
        if ev:
            text=f"<b>{html.escape(ev['title'])}</b>\n{ev['event_time'].astimezone(ZoneInfo(settings.timezone)).strftime('%d/%m %H:%M')} WIB · {ev['status']}\n{html.escape((ev['description'] or '')[:500])}"
            kb=keyboard([[("Batalkan event",f"dash:cancel_event:{eid}")]] if lev<=4 and ev["status"]=="Scheduled" else [],"dash:events")
        else:text="Event tidak ditemukan."
    elif action.startswith("dash:cancel_event:") and lev<=4:
        eid=int(action.split(":")[-1])
        begin(context,"admin_awaiting","cancel_event",q);context.user_data["admin_awaiting"].update(value="cancel",eid=eid)
        text=f"Batalkan event #{eid}? Data RSVP lama dipertahankan."
        kb=keyboard([[("Konfirmasi","dash:confirm"),("Batal","dash:events")]])
    elif action=="dash:announcements":
        async with db.POOL.acquire() as conn: rows=await conn.fetch("SELECT id,title FROM announcements ORDER BY id DESC LIMIT 8")
        text="<b>Pengumuman</b>\n"+("\n".join(f"#{r['id']} · {html.escape(r['title'])}" for r in rows) or "Belum ada pengumuman.")
        kb=keyboard([],"dash:agenda")
    elif action=="dash:system":
        text="<b>Sistem</b>\nPeriksa kesehatan bot dan pengaturan.\nWelcome, bye dan verification tetap di sini."
        rows=[[("Health","dash:health"),("Log","dash:logs")]]
        if lev<=4:rows += [[("Welcome","dash:form:welcome"),("Bye","dash:form:bye")],[("Verification","dash:toggle:verification_gate"),("Config","dash:form:config")]]
        if lev<=3:rows.append([("Peraturan","dash:form:rules")])
        if is_owner(actor.id):rows.append([("Backup","dash:backup")])
        kb=keyboard(rows,"dash:home")
    elif action=="dash:health":
        text=await call_handler(utility.status_cmd,update,context);kb=keyboard([],"dash:system")
    elif action=="dash:logs":
        text=await call_handler(moderation.logs_cmd,update,context);kb=keyboard([],"dash:system")
    elif action=="dash:backup" and is_owner(actor.id):
        from main import build_database_backup_buffer
        async with db.POOL.acquire() as conn: buf,_,n=await build_database_backup_buffer(conn)
        await context.bot.send_document(actor.id,buf,caption=f"Snapshot JSON · {n} tabel. Gunakan pg_dump untuk restore penuh.")
        text="Snapshot dikirim ke PM.";kb=keyboard([],"dash:system")
    elif action=="dash:attendance_campaign" and lev<=4:
        begin(context,"admin_awaiting","campaign",q);context.user_data["admin_awaiting"]["value"]="send"
        text="Kirim satu tombol pendataan anggota lama ke grup utama? ID lama dipertahankan."
        kb=keyboard([[("Kirim","dash:confirm"),("Batal","dash:members")]])
    elif action.startswith("dash:form:"):
        kind=action.split(":")[-1]
        if kind in FORM_LABELS and kind!="reason" and lev<=FORM_LEVELS[kind] and (kind!="import" or is_owner(actor.id)):
            begin(context,"admin_awaiting",kind,q)
            text=f"<b>{FORM_LABELS[kind]}</b>\nKetik di PM. Berlaku 5 menit."
            kb=keyboard([[("Batal","dash:home")]])
    elif action=="dash:confirm" and flow and "value" in flow:
        context.user_data.pop("admin_awaiting",None)
        kind=flow["kind"];value=flow["value"]
        handlers={"addword":filter_system.addword_cmd,"delword":filter_system.delword_cmd,"importwords":filter_system.importwords_cmd,
            "event":circle.event_cmd,"announce":circle.announcement_cmd,"broadcast":circle.broadcast_cmd,"welcome":greetings.setwelcome_cmd,
            "bye":greetings.setbye_cmd,"rules":circle.setrules_cmd,"config":utility.setconfig_cmd}
        if kind in handlers and lev<=FORM_LEVELS[kind]:
            args=value.split("|",1) if kind=="config" else value.split()
            args=[v.strip() for v in args]
            text=await call_handler(handlers[kind],update,context,args)
        elif kind in ("reason","action","role"):
            async with db.POOL.acquire() as conn:target=await _person(conn,flow["uid"])
            if kind=="role":
                from bot.utils.permissions import ROLE_LEVELS
                if can_assign(actor,rec,target,ROLE_LEVELS.get(value,99)):
                    text=await call_handler(utility.setrole_cmd,update,context,[target["member_code"],value])
                else:text="Perubahan role ditolak."
            else:
                act=flow["act"]
                if can_target(actor,rec,target,min_level=4 if act in ("ban","kick","unban") else 5):
                    handler=getattr(moderation,act+"_cmd")
                    text=await call_handler(handler,update,context,[target["member_code"],*value.split()])
                else:text="Akses target ditolak."
            kb=keyboard([[("Moderasi","dash:moderation")]],"dash:person:"+str(flow["uid"]))
        elif kind=="toggle" and lev<=4:
            if flow["key"]!="auto_backup" or is_owner(actor.id):
                async with db.POOL.acquire() as conn:await set_dynamic_setting(conn,flow["key"],value)
                text=f"Pengaturan {flow['key']} menjadi {value}."
        elif kind=="close_feedback" and lev<=5:
            async with db.POOL.acquire() as conn:
                result=await conn.execute("UPDATE member_feedback SET status='Closed',resolved_by=$1,resolved_at=NOW() WHERE id=$2 AND status='Open'",actor.id,flow["fid"])
            text="Kasus selesai." if result!="UPDATE 0" else "Kasus sudah ditutup."
            kb=keyboard([],"dash:feedback")
        elif kind=="cancel_event" and lev<=4:
            async with db.POOL.acquire() as conn:
                res=await conn.execute("UPDATE events SET status='Cancelled' WHERE id=$1 AND status='Scheduled'",flow["eid"])
            text="Event dibatalkan." if res!="UPDATE 0" else "Event sudah tidak aktif."
            kb=keyboard([],"dash:events")
        elif kind=="campaign" and lev<=4:
            me=await context.bot.get_me()
            await context.bot.send_message(settings.main_group_id,"Pendataan anggota Ruthless. Tekan tombol untuk mendapatkan Member ID otomatis; ID lama tetap berlaku.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Daftar / cek ID",url=f"https://t.me/{me.username}?start=daftar")]]))
            text="Tombol pendataan dikirim."
        elif kind=="import" and is_owner(actor.id):
            ids=flow["ids"];valid=await _import_check(context,ids);added=0;existing=0
            for tg_id,_ in valid:
                try:
                    member=await context.bot.get_chat_member(settings.main_group_id,tg_id)
                    if await registration_block_reason(member,tg_id):continue
                    _,created=await ensure_registered(member.user,activate=True,telegram_status=member.status)
                    added+=int(created);existing+=int(not created)
                except Exception:continue
            text=f"Pendataan selesai.\nBaru: {added}\nSudah ada: {existing}\nDilewati: {len(ids)-added-existing}"
        elif kind=="case":
            rid=flow["rid"]
            async with db.POOL.acquire() as conn:report=await conn.fetchrow("SELECT * FROM reports WHERE id=$1 AND status='Open'",rid)
            if not report:text="Laporan sudah ditangani."
            else:
                target=await get_member_record(report["reported_id"])
                if value=="mute" and not await can_manage_mute(context.bot,actor.id):
                    text="Mute khusus operator dan pemilik grup."
                elif value!="dismiss" and (not target or not can_target(actor,rec,target)):
                    text="Target belum valid atau tidak boleh ditindak."
                else:
                    async with db.POOL.acquire() as conn:
                        claimed=await conn.fetchval("UPDATE reports SET status='Processing' WHERE id=$1 AND status='Open' RETURNING id",rid)
                    if not claimed:text="Kasus sedang ditangani."
                    else:
                        ok=True
                        try:
                            if value=="mute":
                                out=await change_restriction(context.bot,report["chat_id"] or settings.main_group_id,report["reported_id"],"mute",
                                    actor_id=actor.id,minutes=settings.default_mute_minutes,reason=f"Report #{rid}")
                                ok=out.ok;text=out.message
                            elif value=="warn":
                                async with db.POOL.acquire() as conn:
                                    await conn.execute("INSERT INTO warnings(user_id,issued_by,category,level,reason,chat_id) VALUES($1,$2,'Report',2,$3,$4)",
                                        target["id"],actor.id,report["reason"],report["chat_id"] or settings.main_group_id)
                                text="Warning dicatat."
                            else:text="Laporan ditutup."
                        except Exception:ok=False;text="Aksi belum berhasil. Tinjau kembali."
                        async with db.POOL.acquire() as conn:
                            await conn.execute("UPDATE reports SET status=$1,resolved_by=$2 WHERE id=$3",
                                ("Dismissed" if value=="dismiss" else "Resolved") if ok else "Open",actor.id if ok else None,rid)
                        if ok:await log_moderation_action(context,actor,f"REPORT_{value.upper()}",report["reported_id"],f"#{rid}")
            kb=keyboard([],"dash:reports")
    await smart_render(q,context,text,kb)

async def handle_admin_interactive_input(update,context):
    if not update.message or not update.effective_chat or update.effective_chat.type!="private":return False
    flow=flow_valid(context,"admin_awaiting",update.effective_chat.id)
    if not flow or "value" in flow:return False
    actor=update.effective_user;row=await get_member_record(actor.id);rec=dict(row) if row else {};lev=level_of(actor,rec)
    kind=flow["kind"]
    if lev>FORM_LEVELS.get(kind,0) or (not is_owner(actor.id) and rec.get("status")!="Active"):
        context.user_data.pop("admin_awaiting",None);return False
    val=(update.message.text or "").strip()
    if not val or len(val)>FORM_CAPS.get(kind,0):
        await update.message.reply_text("Input tidak valid atau terlalu panjang. Coba lagi.");return True
    if kind=="search":
        context.user_data.pop("admin_awaiting",None);context.user_data["staff_search"]=val
        async with db.POOL.acquire() as conn:text,kb=await _list_members(conn,0,val)
        await edit_tracked_panel(context,update.message,text,kb);return True
    if kind=="import":
        if not is_owner(actor.id):return False
        import re
        items=[p for p in re.split(r"[\s,;]+",val) if p]
        if not items or len(items)>50 or any(not v.isdigit() or len(v)>18 for v in items):
            await update.message.reply_text("Masukkan maksimal 50 Telegram ID angka, bukan username atau Member ID.");return True
        ids=list(dict.fromkeys(map(int,items)))
        valid=await _import_check(context,ids)
        flow["ids"]=ids;flow["value"]="import"
        detail="\n".join(f"{html.escape(name[:40])} · {tg_id}" for tg_id,name in valid[:10])
        text=f"<b>Preview import</b>\nTerverifikasi: {len(valid)}/{len(ids)}\n{detail}\nID lama tetap, yang tidak memenuhi syarat dilewati."
    else:
        flow["value"]=val;text="<b>Konfirmasi</b>\n"+html.escape(val)
        if kind=="reason":text=f"<b>{flow['act'].upper()}</b>\n"+html.escape(val)
    await edit_tracked_panel(context,update.message,text,keyboard([[("Konfirmasi","dash:confirm"),("Batal","dash:home")]]))
    return True
