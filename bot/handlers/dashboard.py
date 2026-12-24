import html
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.utils.permissions import ROLE_LEVELS, get_member_record, is_owner, log_moderation_action, require_role
from bot.utils.group_sync import native_role_state, get_native_role
from bot.utils.ui_helper import edit_tracked_panel, smart_render

DYNAMIC_CONFIG_DEFAULTS: dict[str, str] = {
    "filter_enabled": "on",
    "filter_min_level": "1",
    "filter_auto_delete": "on",
    "filter_notify_admin": "on",
    "anti_link": "on",
    "anti_flood": "on",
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

def can_set_config(actor, rec, key):
    """One authority matrix for direct commands and dashboard confirmations."""
    if key == "auto_backup":
        return is_owner(actor.id)
    if key == "circle_rules":
        return level_of(actor, rec) <= 3
    return key in DYNAMIC_CONFIG_DEFAULTS and level_of(actor, rec) <= 4


async def staff_record(context, actor, record):
    from bot.lifecycle import refresh_member_access
    if not record:
        return None
    rec, reason, native = await refresh_member_access(context.bot, actor, dict(record))
    if reason or not rec:
        return None
    rec = dict(rec)
    if rec.get("status") != "Active":
        return None
    if is_owner(actor.id):
        return rec
    if native is None or native.status not in ("administrator", "creator"):
        return None
    if rec.get("role_name") == "Founder" and native.status != "creator":
        return None
    return rec if level_of(actor, rec) <= 5 else None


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
    if context.user_data.get("unsent_draft"):
        context.user_data["unsent_draft"].pop("input",None)
        context.user_data["unsent_draft"].pop("previewed",None)
    async with db.POOL.acquire() as conn:text,kb=await home_panel(conn,context.user_data.get("member"))
    sent=await update.message.reply_text(text,reply_markup=kb,parse_mode="HTML")
    context.user_data["ui_panel_msg_id"]=sent.message_id;context.user_data["ui_panel_chat_id"]=sent.chat_id

STAFF_VIEWS={"0":"active","1":"sanctions","2":"history","3":"all"}
STAFF_VIEW_TITLES={"active":"Anggota aktif","sanctions":"Sanksi aktif / tercatat",
                   "history":"Riwayat / nonaktif","all":"Semua data anggota"}
STATUS_LABELS={"Active":"Aktif","Restricted":"Dibatasi","Banned":"Diban","Left":"Keluar","Inactive":"Nonaktif"}


def _staff_scope(context, restricted=False):
    if "staff_list_scope" not in context.user_data:
        context.user_data["staff_list_scope"]={"view":"sanctions" if restricted else "active","search":"","offset":0,"role":""}
    scope=context.user_data["staff_list_scope"]
    # Existing in-memory staff panels from the previous version still work.
    if scope.get("view") not in STAFF_VIEW_TITLES:
        scope["view"]="sanctions" if scope.get("restricted",False) else "active"
    return scope


def _list_back(context):
    return f"dash:page:{_staff_scope(context)['offset']}"


async def _list_members(conn, offset=0, search="", restricted=False, role="", *, view=None, scope_state=None):
    view=view or ("sanctions" if restricted else "active")
    if view not in STAFF_VIEW_TITLES:view="active"
    offset=max(0,offset)
    # User-entered % and _ are literal, not SQL wildcard controls.
    pattern = "%" + search.lstrip("@").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    where="""FROM users u LEFT JOIN memberships m ON u.id=m.user_id LEFT JOIN roles r ON r.id=u.role_id
        WHERE (u.member_code ILIKE $1 OR u.display_name ILIKE $1 OR COALESCE(u.username,'') ILIKE $1
            OR u.telegram_id::text = substring($1 from '^%([0-9]{1,18})%$'))
        AND ($2::text='all'
            OR ($2='active' AND m.status='Active')
            OR ($2='sanctions' AND m.status IN ('Restricted','Banned'))
            OR ($2='history' AND COALESCE(m.status,'Inactive')<>'Active'))
        AND ($4::text='' OR r.name=$4)"""
    query="SELECT u.id,u.member_code,u.display_name,COALESCE(m.status,'Inactive') AS status "+where+" ORDER BY u.id LIMIT 7 OFFSET $3"
    rows=await conn.fetch(query,pattern,view,offset,role)
    if not rows and offset:
        # Roster can shrink while the staff member is on the final page.
        total=await conn.fetchval("SELECT COUNT(*) "+where.replace("$4","$3"),pattern,view,role)
        offset=max(0,((int(total or 0)-1)//6)*6)
        rows=await conn.fetch(query,pattern,view,offset,role)
    if scope_state is not None:scope_state["offset"]=offset
    btn=[]
    for i,r in enumerate(rows[:6],offset+1):
        label=f"{i:02d} · {r['display_name'][:24]}"
        if view!="active":label+=f" · {STATUS_LABELS.get(r['status'],r['status'])}"
        btn.append([(label,f"dash:person:{r['id']}")])
    pages=[]
    if offset:pages.append(("Sebelumnya",f"dash:page:{max(0,offset-6)}"))
    if len(rows)>6:pages.append(("Berikutnya",f"dash:page:{offset+6}"))
    if pages:btn.append(pages)
    btn.append([("Cari anggota","dash:form:search"),("Role","dash:rolefilter")])
    if view!="sanctions":
        modes=[("Aktif","active"),("Riwayat","history"),("Semua","all")]
        btn.append([(("✓ " if view==key else "")+label,f"dash:view:{key}") for label,key in modes])
    if search or role:btn.append([("Reset filter","dash:resetfilter")])
    summary=(f"\nCari: {html.escape(search)}" if search else "")+(f"\nRole: {html.escape(role)}" if role else "")
    desc="Nomor urut daftar, bukan Member ID." if rows else "Tidak ada hasil."
    return f"<b>{STAFF_VIEW_TITLES[view]}</b>{summary}\n{desc}",keyboard(btn,"dash:moderation" if view=="sanctions" else "dash:members")


async def _render_staff_list(conn, context):
    scope=_staff_scope(context)
    return await _list_members(conn,scope["offset"],scope["search"],role=scope["role"],
                               view=scope["view"],scope_state=scope)

async def _person(conn,uid):
    row=await conn.fetchrow("""SELECT u.id,u.telegram_id,u.member_code,u.display_name,COALESCE(m.status,'Inactive') AS status,r.name AS role_name,r.hierarchy_level
        FROM users u LEFT JOIN roles r ON r.id=u.role_id LEFT JOIN memberships m ON m.user_id=u.id WHERE u.id=$1""",uid)
    return dict(row) if row else None

def _actions(person,actor,rec,allow_mute=False,role_options=()):
    rows=[]
    if can_target(actor,rec,person):
        rows.append([("Warn","dash:act:warn:"+str(person["id"])),("Unwarn","dash:act:unwarn:"+str(person["id"]))])
        if allow_mute:
            rows.append([("Mute","dash:act:mute:"+str(person["id"])),("Unmute","dash:act:unmute:"+str(person["id"]))])
    if can_target(actor,rec,person,min_level=4):
        rows.append([("Ban","dash:act:ban:"+str(person["id"])),("Unban","dash:act:unban:"+str(person["id"]))])
        rows.append([("Kick","dash:act:kick:"+str(person["id"]))])
    if role_options:
        rows.append([("Ubah / sinkron role","dash:roles:"+str(person["id"]))])
    return rows

async def _person_panel(context,uid,actor,rec,more=False):
    from bot.handlers.utility import role_assignment_options
    async with db.POOL.acquire() as conn: person=await _person(conn,uid)
    if not person:return "Anggota tidak ditemukan.",keyboard([],_list_back(context))
    native=await get_native_role(context.bot,person["telegram_id"])
    status=getattr(native,"status","Belum dapat dicek")
    role_name=person["role_name"] or "Member"
    sync_ok,sync_note=native_role_state(native,person["telegram_id"],role_name) if native else (False,"Belum terverifikasi.")
    text=(f"<b>{html.escape(person['display_name'])}</b> · <code>{html.escape(str(person['member_code']))}</code>\n"
        f"Role bot: {html.escape(role_name)}\nCircle: {html.escape(person['status'])}\nTelegram: {html.escape(status)}\n"
        f"Hak native: {'Cocok' if sync_ok else 'Belum cocok'} · {html.escape(sync_note)}")
    allowed=await can_manage_mute(context.bot,actor.id)
    role_options,role_note=await role_assignment_options(context,actor,rec,person) if level_of(actor,rec)<=3 else ([], "")
    all_rows=_actions(person,actor,rec,allowed,())
    if more:return text,keyboard(all_rows,f"dash:person:{uid}")
    primary=[]
    if can_target(actor,rec,person):
        if allowed and status=="restricted" and not getattr(native,"can_send_messages",False):
            primary.append([("Pulihkan akses",f"dash:act:unmute:{uid}")])
        elif allowed and (status=="member" or (status=="restricted" and getattr(native,"can_send_messages",False))):
            primary.append([("Mute",f"dash:act:mute:{uid}")])
        primary.append([("Warn",f"dash:act:warn:{uid}")])
    if level_of(actor,rec)<=3 and person["telegram_id"]!=actor.id and not is_owner(person["telegram_id"]):
        primary.append([("Ubah role" if role_options else "Periksa role",f"dash:roles:{uid}")])
    if all_rows:primary.append([("Lainnya",f"dash:person_more:{uid}")])
    return text,keyboard(primary,_list_back(context))

FORM_CAPS={"search":64,"import":1500,"addword":128,"delword":128,"importwords":2000,"event":600,
    "announce":1000,"broadcast":1000,"welcome":1000,"bye":1000,"rules":2000,"config":120,"reason":500}
FORM_LABELS={"search":"Nama, @username, Member ID atau Telegram ID","import":"Paste Telegram ID anggota, dipisah spasi, baris atau koma (maks 50).",
    "addword":"Kata terlarang lalu level 1–4","delword":"Kata yang akan dihapus","importwords":"Daftar kata, pisahkan koma",
    "event":"Tanggal/waktu WIB (YYYY-MM-DD HH:MM) | Judul | Deskripsi","announce":"Judul | Isi pengumuman",
    "broadcast":"Isi pesan massal (hanya anggota aktif)","welcome":"Teks welcome","bye":"Teks bye","rules":"Isi peraturan",
    "config":"Key | Value","reason":"Alasan tindakan"}
FORM_LEVELS={"search":5,"import":1,"addword":4,"delword":4,"importwords":4,"event":4,"announce":4,
    "broadcast":3,"welcome":4,"bye":4,"rules":3,"config":4,"reason":5}

IMPORT_REASON_LABELS={
    "not_member":"Belum menjadi anggota grup utama",
    "pending_verification":"Gate belum selesai — buka /start",
    "muted":"Akses chat dibatasi atau masih ada sanksi",
    "unavailable":"Status Telegram/database belum dapat dicek",
    "bot":"Akun bot, bukan anggota",
}


async def _import_check(context,ids,*,rejected=None):
    results=[]
    for tg_id in ids:
        reason=None
        try:
            member=await context.bot.get_chat_member(settings.main_group_id,tg_id)
            reason="bot" if member.user.is_bot else await registration_block_reason(member,tg_id)
            if not reason:
                results.append((tg_id,member.user.full_name))
            elif reason=="pending_verification" and rejected is not None:
                # Only expose gate state to the operator reviewing import;
                # do not disclose the nonce or prior permissions.
                async with db.POOL.acquire() as conn:
                    session=await conn.fetchrow("""SELECT restriction_state FROM verification_sessions
                        WHERE chat_id=$1 AND telegram_id=$2 AND completed_at IS NULL""",settings.main_group_id,tg_id)
                state=session.get("restriction_state") if session else None
                label=IMPORT_REASON_LABELS[reason]
                if state:
                    state_label={
                        "planned":"pembatasan belum terkonfirmasi",
                        "applied":"pembatasan diakui Telegram",
                        "restricted":"pembatasan terverifikasi",
                        "legacy":"sesi lama",
                    }.get(state,"sesi tertunda")
                    label+=f" · {state_label} / Telegram {member.status}"
                rejected.append((tg_id,label))
                continue
        except Exception:
            reason="unavailable"
        if reason and rejected is not None:
            rejected.append((tg_id,IMPORT_REASON_LABELS.get(reason,"Tidak memenuhi syarat")))
    return results

async def dashboard_callback(update,context):
    from bot.handlers import moderation,utility,filter_system,circle,greetings
    q=update.callback_query
    if not q or db.POOL is None:return
    if not valid_panel(q,context):
        await q.answer("Buka /dashboard lagi di PM.",show_alert=True);return
    actor=q.from_user
    original=await get_member_record(actor.id)
    rec=await staff_record(context,actor,original)
    if not rec:
        await q.answer("Akses staff tidak aktif atau hak Telegram belum terverifikasi.",show_alert=True);return
    lev=level_of(actor,rec)
    action=q.data
    if context.user_data.get("unsent_draft"):
        context.user_data["unsent_draft"].pop("input",None)
        context.user_data["unsent_draft"].pop("previewed",None)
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
            [("Cari anggota","dash:search:1"),("Filter","dash:filter")],[("Saran & keluhan","dash:feedback")]],"dash:home")
    elif action=="dash:members":
        text="<b>Anggota</b>\nData anggota dan akses circle.\nMember lama bisa didata di sini."
        rows=[[("Anggota aktif","dash:list:0:0"),("Cari","dash:search:0")],
              [("Riwayat","dash:list:2:0"),("Semua data","dash:list:3:0")]]
        if lev<=4:rows.append([("Pendataan grup","dash:attendance_campaign")])
        if is_owner(actor.id):rows.append([("Import ID Telegram","dash:form:import")])
        kb=keyboard(rows,"dash:home")
    elif action.startswith("dash:list:"):
        try: _,_,r,p=action.split(":");offset=max(0,int(p));view=STAFF_VIEWS.get(r,"active")
        except ValueError:offset=0;view="active"
        context.user_data["staff_list_scope"]={"view":view,"search":"","offset":offset,"role":""}
        async with db.POOL.acquire() as conn:text,kb=await _render_staff_list(conn,context)
    elif action.startswith("dash:view:"):
        view=action.split(":")[-1]
        if view not in STAFF_VIEW_TITLES or view=="sanctions":return
        _staff_scope(context).update(view=view,offset=0)
        async with db.POOL.acquire() as conn:text,kb=await _render_staff_list(conn,context)
    elif action.startswith("dash:page:"):
        try:offset=max(0,int(action.split(":")[-1]))
        except ValueError:offset=0
        _staff_scope(context)["offset"]=offset
        async with db.POOL.acquire() as conn:text,kb=await _render_staff_list(conn,context)
    elif action=="dash:resetfilter":
        _staff_scope(context).update(search="",offset=0,role="")
        async with db.POOL.acquire() as conn:text,kb=await _render_staff_list(conn,context)
    elif action=="dash:rolefilter":
        text="<b>Filter role</b>\nPilih role."
        rows=[[("Semua role","dash:rolereset")]] + [[(name,f"dash:rolefilter:{level}")] for name,level in ROLE_LEVELS.items()]
        kb=keyboard(rows,_list_back(context))
    elif action.startswith("dash:rolefilter:") or action=="dash:rolereset":
        role=next((name for name,level in ROLE_LEVELS.items() if str(level)==action.split(":")[-1]),"")
        _staff_scope(context).update(role=role,offset=0)
        async with db.POOL.acquire() as conn:text,kb=await _render_staff_list(conn,context)
    elif action.startswith("dash:search:") or action=="dash:form:search":
        if action.startswith("dash:search:"):
            context.user_data["staff_list_scope"]={"view":STAFF_VIEWS.get(action.split(":")[-1],"active"),"search":"","offset":0,"role":""}
        begin(context,"admin_awaiting","search",q)
        text=f"<b>{FORM_LABELS['search']}</b>\nKetik di PM. Berlaku 5 menit."
        kb=keyboard([[( "Batal", _list_back(context))]])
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
        options,note=await utility.role_assignment_options(context,actor,rec,target)
        text=f"<b>Role {html.escape(str(target['member_code']))}</b>\n{html.escape(note)}" if target else "Target tidak valid."
        kb=keyboard([[(f"Sinkron ulang · {role}" if role==target.get("role_name") else role,f"dash:role:{uid}:{ROLE_LEVELS[role]}")] for role in options],f"dash:person:{uid}")
    elif action.startswith("dash:role:") and lev<=3:
        _,_,uid,idx=action.split(":");uid=int(uid);idx=int(idx)
        role=next((r for r,i in ROLE_LEVELS.items() if i==idx),None)
        async with db.POOL.acquire() as conn:target=await _person(conn,uid)
        options,note=await utility.role_assignment_options(context,actor,rec,target)
        if role and role in options:
            begin(context,"admin_awaiting","role",q)
            context.user_data["admin_awaiting"].update(uid=uid,value=role)
            text=f"<b>Konfirmasi role</b>\n{html.escape(str(target['member_code']))} → {html.escape(role)}\nHak Telegram akan dicek dan diselaraskan; bukan perubahan massal."
            kb=keyboard([[( "Konfirmasi","dash:confirm"),("Batal",f"dash:person:{uid}")]])
        else:
            text=html.escape(note);kb=keyboard([],f"dash:person:{uid}")
    elif action=="dash:feedback" or action.startswith("dash:feedbackpage:"):
        page=max(0,int(action.split(":")[-1])) if action.startswith("dash:feedbackpage:") else 0
        context.user_data["feedback_page"]=page
        async with db.POOL.acquire() as conn: rows=await conn.fetch("SELECT id,kind FROM member_feedback WHERE status='Open' ORDER BY id LIMIT 9 OFFSET $1",page*8)
        text="<b>Saran & keluhan</b>\n"+("Pilih kasus." if rows else "Tidak ada kasus terbuka.")
        rows_btn=[[(f"#{r['id']} · {r['kind']}",f"dash:feedback_detail:{r['id']}")] for r in rows[:8]]
        nav=[]
        if page:nav.append(("Sebelumnya",f"dash:feedbackpage:{page-1}"))
        if len(rows)>8:nav.append(("Berikutnya",f"dash:feedbackpage:{page+1}"))
        if nav:rows_btn.append(nav)
        kb=keyboard(rows_btn,"dash:moderation")
    elif action.startswith("dash:feedback_detail:"):
        fid=int(action.split(":")[-1])
        async with db.POOL.acquire() as conn: row=await conn.fetchrow("SELECT * FROM member_feedback WHERE id=$1",fid)
        if row:
            text=f"<b>#{fid} · {row['kind']}</b>\nPengirim: <code>{row['telegram_id']}</code>\n{html.escape(row['body'])}\nStatus: {row['status']}"
            kb=keyboard([[("Tandai selesai",f"dash:feedback_close:{fid}")]] if row["status"]=="Open" else [],f"dash:feedbackpage:{context.user_data.get('feedback_page',0)}")
    elif action.startswith("dash:feedback_close:"):
        fid=int(action.split(":")[-1]);begin(context,"admin_awaiting","close_feedback",q)
        context.user_data["admin_awaiting"].update(value="close",fid=fid)
        text=f"Tandai kasus #{fid} selesai?";kb=keyboard([[("Konfirmasi","dash:confirm"),("Batal","dash:feedback")]])
    elif action=="dash:reports" or action.startswith("dash:reportpage:"):
        page=max(0,int(action.split(":")[-1])) if action.startswith("dash:reportpage:") else 0
        context.user_data["report_page"]=page
        async with db.POOL.acquire() as conn:
            rows=await conn.fetch("SELECT id,reported_id,reason FROM reports WHERE status='Open' ORDER BY id LIMIT 9 OFFSET $1",page*8)
        text="<b>Laporan terbuka</b>\n"+("Pilih kasus untuk review." if rows else "Tidak ada laporan.")
        rows_btn=[[(f"#{r['id']} · {r['reason'][:24]}",f"dash:report:{r['id']}")] for r in rows[:8]]
        nav=[]
        if page:nav.append(("Sebelumnya",f"dash:reportpage:{page-1}"))
        if len(rows)>8:nav.append(("Berikutnya",f"dash:reportpage:{page+1}"))
        if nav:rows_btn.append(nav)
        kb=keyboard(rows_btn,"dash:moderation")
    elif action.startswith("dash:report:"):
        rid=int(action.split(":")[-1])
        async with db.POOL.acquire() as conn:report=await conn.fetchrow("SELECT * FROM reports WHERE id=$1",rid)
        if report and report["status"]=="Open":
            text=f"<b>Report #{rid}</b>\nTarget: <code>{report['reported_id']}</code>\n{html.escape(report['reason'])}"
            buttons=[("Warn","dash:case:warn:"+str(rid))]
            if await can_manage_mute(context.bot,actor.id):buttons.append(("Mute","dash:case:mute:"+str(rid)))
            kb=keyboard([buttons,[("Tutup","dash:case:dismiss:"+str(rid))]],f"dash:reportpage:{context.user_data.get('report_page',0)}")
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
        rows=[[("Daftar kata","dash:wordlist"),("Log filter","dash:filterlogs:1")]]
        if lev<=4:rows += [[("Tambah","dash:form:addword"),("Hapus","dash:form:delword")],
            [("Import kata","dash:form:importwords"),("Pengaturan","dash:filter_toggles")]]
        kb=keyboard(rows,"dash:moderation")
    elif action=="dash:wordlist" or action.startswith(("dash:wordlist:","dash:filterlogs:")):
        page=max(1,int(action.split(":")[-1])) if action!="dash:wordlist" else 1
        logs=action.startswith("dash:filterlogs:")
        render=filter_system.render_filterlog_page if logs else filter_system.render_wordlist_page
        async with db.POOL.acquire() as conn:
            text,page,total=await render(conn,page)
        path="dash:filterlogs" if logs else "dash:wordlist"
        nav=[]
        if page>1:nav.append(("Sebelumnya",f"{path}:{page-1}"))
        if page<total:nav.append(("Berikutnya",f"{path}:{page+1}"))
        kb=keyboard([nav] if nav else [],"dash:filter")
    elif action=="dash:filter_toggles" and lev<=4:
        async with db.POOL.acquire() as conn:
            keys=[("Filter","filter_enabled"),("Anti-link","anti_link"),("Anti-flood","anti_flood"),("Auto-delete","filter_auto_delete"),("Notify staff","filter_notify_admin")]
            rows=[[(f"{label}: {(await get_dynamic_setting(conn,key)).upper()}",f"dash:toggle:{key}")] for label,key in keys]
        text="<b>Pengaturan filter</b>";kb=keyboard(rows,"dash:filter")
    elif action.startswith("dash:toggle:") and lev<=4:
        key=action.split(":")[-1]
        if key in DYNAMIC_CONFIG_DEFAULTS and DYNAMIC_CONFIG_DEFAULTS[key] in ("on","off"):
            if not can_set_config(actor,rec,key): text="Akses konfigurasi ditolak."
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
        from bot.handlers import christmas
        if christmas.seasonal():rows.append([("Aset Natal","dash:christmas")])
        if christmas.available() and lev<=4:rows.append([("Moderasi Mading","dash:board")])
        kb=keyboard(rows,"dash:home")
    elif action=="dash:christmas" or action.startswith("dash:christmas:"):
        from bot.handlers import christmas
        text,kb=await christmas.staff_action(q,context,action)
    elif action=="dash:board" or action.startswith("dash:board:"):
        from bot.handlers import christmas_board
        actual=await get_native_role(context.bot,actor.id)
        text,kb=await christmas_board.staff_action(q,context,action,rec,actual)
    elif action=="dash:events":
        async with db.POOL.acquire() as conn:
            rows=await conn.fetch("SELECT id,title,event_time,status FROM events WHERE event_time>=NOW() - interval '2 hours' ORDER BY event_time LIMIT 8")
        text="<b>Agenda</b>\n"+("\n".join(f"#{r['id']} · {html.escape(r['title'])} · {r['status']}" for r in rows) or "Belum ada agenda.")
        kb=keyboard([[(r["title"][:32],f"dash:event:{r['id']}")] for r in rows],"dash:agenda")
    elif action.startswith("dash:event:"):
        eid=int(action.split(":")[-1])
        async with db.POOL.acquire() as conn: ev=await conn.fetchrow("SELECT id,title,event_time,status,description FROM events WHERE id=$1",eid)
        if ev:
            text=f"<b>{html.escape(ev['title'])}</b>\n{ev['event_time'].astimezone(ZoneInfo(settings.timezone)).strftime('%d/%m %H:%M')} WIB · {ev['status']}\n{html.escape((ev['description'] or '')[:500])}"
            kb=keyboard([[("Batalkan event",f"dash:cancel_event:{eid}")]] if lev<=4 and ev["status"]=="Scheduled" and ev["event_time"]>datetime.now(ZoneInfo(settings.timezone)) else [],"dash:events")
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
        rows=[[("Health","dash:health"),("Log","dash:logs")],[("Panduan Staff","dash:guide")]]
        if lev<=4:rows += [[("Welcome","dash:form:welcome"),("Bye","dash:form:bye")],[("Verification","dash:toggle:verification_gate"),("Config","dash:form:config")]]
        if lev<=3:rows.append([("Peraturan","dash:form:rules")])
        if is_owner(actor.id):rows.append([("Backup","dash:backup"),("Panduan Operator","dash:guide_operator")])
        kb=keyboard(rows,"dash:home")
    elif action in ("dash:guide","dash:guide_operator"):
        from bot.utils.guides import send_manual, staff_guide_edition
        native=await get_native_role(context.bot,actor.id)
        edition=staff_guide_edition(operator=is_owner(actor.id),native_status=getattr(native,"status",None),full=action=="dash:guide_operator")
        if edition is None:
            text="Akses panduan ini tidak tersedia."
        else:
            ok=await send_manual(context.bot,chat_id=q.message.chat_id,actor_id=actor.id,edition=edition)
            text="Buku Panduan dikirim ke PM." if ok else "Buku Panduan belum bisa dikirim. Coba lagi nanti."
        kb=keyboard([], "dash:system")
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
                options,note=await utility.role_assignment_options(context,actor,rec,target)
                if value in options:
                    text=await call_handler(utility.setrole_cmd,update,context,[str(target["telegram_id"]),value])
                else:text="Perubahan role ditolak."
            else:
                act=flow["act"]
                if can_target(actor,rec,target,min_level=4 if act in ("ban","kick","unban") else 5):
                    handler=getattr(moderation,act+"_cmd")
                    text=await call_handler(handler,update,context,[str(target["telegram_id"]),*value.split()])
                else:text="Akses target ditolak."
            kb=keyboard([[("Moderasi","dash:moderation")]],"dash:person:"+str(flow["uid"]))
        elif kind=="toggle" and lev<=4:
            if can_set_config(actor,rec,flow["key"]) and value in ("on","off"):
                async with db.POOL.acquire() as conn:await set_dynamic_setting(conn,flow["key"],value)
                text=f"Pengaturan {flow['key']} menjadi {value}."
        elif kind=="close_feedback" and lev<=5:
            async with db.POOL.acquire() as conn:
                result=await conn.execute("UPDATE member_feedback SET status='Closed',resolved_by=$1,resolved_at=NOW() WHERE id=$2 AND status='Open'",actor.id,flow["fid"])
            text="Kasus selesai." if result!="UPDATE 0" else "Kasus sudah ditutup."
            kb=keyboard([],"dash:feedback")
        elif kind=="cancel_event" and lev<=4:
            text=await circle.cancel_event(context,flow["eid"])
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
    actor=update.effective_user;row=await get_member_record(actor.id);rec=await staff_record(context,actor,row)
    kind=flow["kind"]
    if not rec or level_of(actor,rec)>FORM_LEVELS.get(kind,0):
        context.user_data.pop("admin_awaiting",None);return False
    val=(update.message.text or "").strip()
    if not val or len(val)>FORM_CAPS.get(kind,0):
        await update.message.reply_text("Input tidak valid atau terlalu panjang. Coba lagi.");return True
    if kind=="search":
        context.user_data.pop("admin_awaiting",None);_staff_scope(context).update(search=val,offset=0)
        async with db.POOL.acquire() as conn:text,kb=await _render_staff_list(conn,context)
        await edit_tracked_panel(context,update.message,text,kb);return True
    if kind=="import":
        if not is_owner(actor.id):return False
        import re
        items=[p for p in re.split(r"[\s,;]+",val) if p]
        if not items or len(items)>50 or any(not v.isdigit() or len(v)>18 for v in items):
            await update.message.reply_text("Masukkan maksimal 50 Telegram ID angka, bukan username atau Member ID.");return True
        ids=list(dict.fromkeys(map(int,items)))
        rejected=[]
        valid=await _import_check(context,ids,rejected=rejected)
        flow["ids"]=ids;flow["value"]="import"
        detail="\n".join(f"{html.escape(name[:40])} · {tg_id}" for tg_id,name in valid[:10])
        blocked="\n".join(f"{tg_id} · {html.escape(reason)}" for tg_id,reason in rejected[:10])
        text=f"<b>Preview import</b>\nTerverifikasi: {len(valid)}/{len(ids)}\n{detail}"
        if blocked:
            text+=f"\n\n<b>Belum memenuhi syarat</b>\n{blocked}"
        text+="\n\nID lama tetap. Verifikasi ulang sebelum menyimpan."
    else:
        flow["value"]=val;text="<b>Konfirmasi</b>\n"+html.escape(val)
        if kind=="reason":text=f"<b>{flow['act'].upper()}</b>\n"+html.escape(val)
    await edit_tracked_panel(context,update.message,text,keyboard([[("Konfirmasi","dash:confirm"),("Batal","dash:home")]]))
    return True
