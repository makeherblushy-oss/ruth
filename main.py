import asyncio
import html
import io
import json
import logging
import random
import traceback
import secrets
from telegram.ext import TypeHandler, ApplicationHandlerStop
from bot.lifecycle import (ensure_registered, present, sync_membership, text_access,
    classify_membership, active_sanction, pending_gate, membership_operation_lock, registration_block_reason)
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
from telegram import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from bot import database as db
from bot.config import settings
from bot.handlers import (
    christmas,
    christmas_board,
    circle,
    dashboard,
    filter_system,
    greetings,
    member,
    member_callbacks,
    member_codes,
    menfess,
    moderation,
    roleplay,
    social,
    utility,
)
from bot.handlers.dashboard import get_dynamic_setting
from bot.utils.permissions import get_member_record, is_owner

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(settings.circle_name)


async def configured_unsent_channel(chat, bot):
    """Only the two configured Telegram channels may bypass the group guard."""
    if chat.type != "channel":
        return False
    refs = [menfess.channel_id(settings.main_channel_id), menfess.channel_id(settings.menfess_channel_id)]
    names = {str(name).casefold() for name in
             [getattr(chat,"username",None),*(getattr(chat,"active_usernames",None) or [])] if name}
    for ref in refs:
        if isinstance(ref,int) and ref==chat.id:
            return True
        if isinstance(ref,str):
            if ref.lstrip("@").casefold() in names:
                return True
            # A public alias may not be included in the abbreviated update.
            try:
                resolved=await bot.get_chat(ref)
                if resolved.type=="channel" and resolved.id==chat.id:return True
            except Exception:
                continue
    return False


async def enforce_allowed_groups(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    if not chat or chat.type == "private":
        return
    if chat.type=="channel" and await configured_unsent_channel(chat,context.bot):
        # Channel membership/posts are not group verification, RP or moderation updates.
        raise ApplicationHandlerStop()
    if chat.id not in set(settings.allowed_group_ids) | {settings.main_group_id,settings.log_group_id}:
        logger.warning("Akses ditolak dari grup/channel tidak terdaftar (chat_id=%s)", chat.id)
        try:
            await context.bot.leave_chat(chat.id)
        except Exception:
            logger.warning("Tidak dapat keluar dari grup/channel asing")
        raise ApplicationHandlerStop()


async def _safe_join_log(context, text):
    try:
        await context.bot.send_message(chat_id=settings.log_group_id,text=text,parse_mode="HTML")
    except Exception:
        logger.warning("Gagal mengirim log join/out")


def _gate_error_category(exc):
    """Useful Telegram diagnosis without logging raw tokens or API payloads."""
    # Avoid exposing raw exception details in the log channel.
    message = str(exc).lower()
    if any(x in message for x in ("not enough rights", "chat_admin_required", "need administrator", "not an administrator", "administrator rights", "not enough permissions", "right_forbidden")):
        return "hak admin bot kurang (cek Membatasi Anggota)"
    if any(x in message for x in ("user not found", "participant_id_invalid", "member not found")):
        return "anggota tidak dapat ditemukan"
    if any(x in message for x in ("chat not found", "bot is not a member", "bot was kicked")):
        return "akses bot ke grup belum tersedia"
    if "timed out" in message or "timeout" in message:
        return "Telegram timeout"
    if "gate restriction not verified" in message:
        return "Telegram belum melaporkan pembatasan"
    if "gate restriction rejected" in message:
        return "Telegram menolak pembatasan"
    return type(exc).__name__


async def _confirm_gate_restriction(bot,chat_id,telegram_id):
    # Telegram can briefly return the old member status immediately after
    # restrictChatMember. Retry read-only status, never repeat the mute.
    for attempt in range(3):
        actual=await bot.get_chat_member(chat_id,telegram_id)
        if classify_membership(actual)=="Restricted":
            return actual
        if not present(actual):
            break
        if attempt<2:
            await asyncio.sleep(.35)
    raise RuntimeError("Gate restriction not verified")


async def track_chat_member_updates(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cmu=update.chat_member
    if not cmu or not update.effective_chat or update.effective_chat.id!=settings.main_group_id or db.POOL is None:
        return
    old,new=cmu.old_chat_member,cmu.new_chat_member
    user=new.user
    if user.is_bot:return
    chat_id=settings.main_group_id
    # Direct native owner/operator action is explicit recovery, unlike
    # merely observing stale status. Record it so the old sanction cannot
    # keep blocking a member after a deliberate native recovery.
    actor=getattr(cmu,"from_user",None)
    old_state,new_state=classify_membership(old),classify_membership(new)
    reverse=("unban" if old_state=="Banned" and new_state!="Banned" else
             "unmute" if old_state=="Restricted" and new_state=="Active" else None)
    if actor and not getattr(actor,"is_bot",False) and reverse:
        from bot.moderation_service import can_manage_mute
        if await can_manage_mute(context.bot,actor.id):
            async with membership_operation_lock(user.id) as conn:
                try:
                    actual=await context.bot.get_chat_member(chat_id,user.id)
                    state=classify_membership(actual)
                    observed=(state!="Banned" if reverse=="unban" else state=="Active")
                    if observed:
                        await conn.execute("""INSERT INTO moderation_operations
                            (chat_id,telegram_id,actor_id,action,reason,result,actual_status,finished_at)
                            VALUES($1,$2,$3,$4,'Native owner recovery','success',$5,NOW())""",
                            chat_id,user.id,actor.id,reverse,actual.status)
                        if not await pending_gate(conn,user.id):
                            await conn.execute("""UPDATE memberships m SET status=$1,updated_at=NOW(),updated_by=$2
                                FROM users u WHERE u.id=m.user_id AND u.telegram_id=$3""",
                                state,actor.id,user.id)
                except Exception:
                    logger.warning("Native moderation recovery could not be reconciled")
    if not present(old) and present(new):
        async with db.POOL.acquire() as conn:
            gate=(await get_dynamic_setting(conn,"verification_gate"))=="on"
        existing=await get_member_record(user.id)
        if existing and existing["status"]=="Banned":
            await _safe_join_log(context,f"{user.mention_html()} masuk kembali; status ban internal perlu ditinjau.")
            return
        if not text_access(new):
            if existing:await sync_membership(user.id,classify_membership(new))
            return
        if not existing and gate and not is_owner(user.id) and new.status not in ("administrator","creator"):
            nonce=secrets.token_hex(8)
            stage="sesi gate"
            try:
                async with membership_operation_lock(user.id) as conn:
                    stage="cek sanksi"
                    if await active_sanction(conn,user.id):return
                    stage="cek anggota aktual"
                    actual=await context.bot.get_chat_member(chat_id,user.id)
                    if not text_access(actual):return
                    # Durable intent BEFORE touching Telegram. A failed database
                    # write never leaves a new member muted without a session.
                    from bot.moderation_service import _snapshot
                    previous=json.dumps(_snapshot(actual))
                    stage="simpan sesi"
                    await conn.execute("""INSERT INTO verification_sessions
                        (chat_id,telegram_id,nonce,restriction_state,previous_permissions) VALUES($1,$2,$3,'planned',$4)
                        ON CONFLICT(chat_id,telegram_id) DO UPDATE SET
                        nonce=EXCLUDED.nonce,created_at=NOW(),completed_at=NULL,restriction_state='planned',
                        previous_permissions=EXCLUDED.previous_permissions""",
                        chat_id,user.id,nonce,previous)
                    stage="batasi anggota Telegram"
                    acknowledged=await context.bot.restrict_chat_member(chat_id,user.id,ChatPermissions.no_permissions(),
                        use_independent_chat_permissions=True)
                    if acknowledged is False:
                        raise RuntimeError("Gate restriction rejected")
                    # Record an explicit positive Telegram acknowledgement before
                    # the follow-up read. If that read times out, this is not an
                    # unknown 'planned' mute: the bot knows it performed it.
                    if acknowledged is True:
                        stage="simpan bukti pembatasan"
                        await conn.execute("""UPDATE verification_sessions SET restriction_state='applied'
                            WHERE chat_id=$1 AND telegram_id=$2 AND nonce=$3 AND restriction_state='planned'""",
                            chat_id,user.id,nonce)
                    stage="cek pembatasan aktual"
                    await _confirm_gate_restriction(context.bot,chat_id,user.id)
                    stage="simpan status gate"
                    await conn.execute("""UPDATE verification_sessions SET restriction_state='restricted'
                        WHERE chat_id=$1 AND telegram_id=$2 AND nonce=$3""",chat_id,user.id,nonce)
                stage="kirim tombol verifikasi"
                await context.bot.send_message(chat_id,
                    f"Hai, {user.mention_html()}. Verifikasi untuk mendapatkan Member ID dan membuka akses.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Verifikasi & masuk",callback_data=f"vgate:{nonce}:{user.id}")]]),
                    parse_mode="HTML")
            except Exception as exc:
                category=_gate_error_category(exc)
                logger.warning("Gate gagal stage=%s error=%s",stage,category)
                await _safe_join_log(context,
                    f"<b>Gate gagal</b> · {user.mention_html()}\n"
                    f"Tahap: {html.escape(stage)}\nPenyebab: {html.escape(category)}\n"
                    "Minta anggota buka /start. Cek pembatasan Telegram dan sanksi sebelum pemulihan.")
                # If the gate was durably created but the next step failed,
                # issue its existing token only (never create a second session,
                # unmute, or retry a native restriction). If the initial send
                # timed out, avoid a potentially duplicated group prompt.
                if stage != "kirim tombol verifikasi":
                    try:
                        async with db.POOL.acquire() as conn:
                            session=await pending_gate(conn,user.id)
                        if session and session["nonce"]==nonce:
                            await context.bot.send_message(chat_id,
                                f"{user.mention_html()}, verifikasi masuk belum selesai. "
                                "Gunakan tombol ini atau buka /start di PM Devon.",
                                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(
                                    "Verifikasi & masuk",callback_data=f"vgate:{nonce}:{user.id}")]]),
                                parse_mode="HTML")
                    except Exception:
                        logger.warning("Tombol pemulihan gate tidak terkirim")
        else:
            reason=await registration_block_reason(new,user.id)
            if reason:return
            code,_=await ensure_registered(user,activate=True,telegram_status=new.status)
            if existing and existing["status"]=="Restricted":
                await sync_membership(user.id,"Active")
            await greetings.dispatch_greeting(context,chat_id,user,"welcome")
            await _safe_join_log(context,f"<b>Member masuk</b> · {user.mention_html()} · <code>{html.escape(code)}</code>")
    elif present(old) and not present(new):
        async with membership_operation_lock(user.id) as conn:
            # Confirm the update still reflects reality before clearing pending gate.
            try:actual=await context.bot.get_chat_member(chat_id,user.id)
            except Exception:return
            if present(actual):return
            await conn.execute("DELETE FROM verification_sessions WHERE chat_id=$1 AND telegram_id=$2",chat_id,user.id)
            await sync_membership(user.id,classify_membership(actual))
        await greetings.dispatch_greeting(context,chat_id,user,"bye")
        await _safe_join_log(context,f"<b>Member keluar</b> · {user.mention_html()} ({html.escape(new.status)})")
    elif present(old) and present(new):
        existing=await get_member_record(user.id)
        if not existing:return
        # Restricted→restricted can change text permissions independently.
        if classify_membership(old)!=classify_membership(new):
            async with membership_operation_lock(user.id) as conn:
                try:actual=await context.bot.get_chat_member(chat_id,user.id)
                except Exception:return
                state=classify_membership(actual)
                if state!="Active" or (not await active_sanction(conn,user.id) and not await pending_gate(conn,user.id)):
                    await sync_membership(user.id,state)


async def verification_gate_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query=update.callback_query
    if not query or not query.data or not query.message or db.POOL is None:return
    parts=query.data.split(":")
    user=query.from_user
    chat_id=settings.main_group_id
    # Private recovery uses the SAME group-bound nonce and the same Telegram UID.
    if len(parts)!=3 or not parts[2].isdigit() or user.id!=int(parts[2]) or query.message.chat_id not in (chat_id,user.id):
        await query.answer("Tombol ini bukan untuk kamu.",show_alert=True);return
    stage="baca sesi"
    try:
        async with membership_operation_lock(user.id) as conn:
            session=await conn.fetchrow("""SELECT nonce,completed_at,created_at,restriction_state,previous_permissions
                FROM verification_sessions WHERE chat_id=$1 AND telegram_id=$2""",chat_id,user.id)
            if not session or session["nonce"]!=parts[1] or session["completed_at"]:
                await query.answer("Tombol sudah tidak berlaku. Buka /start untuk cek akses.",show_alert=True);return
            if await active_sanction(conn,user.id):
                await query.answer("Ada proses moderasi. Hubungi staff.",show_alert=True);return
            record=await get_member_record(user.id)
            if record and record["status"]=="Banned":
                await query.answer("Ada sanksi aktif. Hubungi staff.",show_alert=True);return
            stage="cek status Telegram"
            actual=await context.bot.get_chat_member(chat_id,user.id)
            if not present(actual):
                await query.answer("Kamu bukan anggota aktif grup ini.",show_alert=True);return
            if not text_access(actual):
                # A planned/unknown restriction could be unrelated to the gate.
                # A positively acknowledged bot restriction is recoverable even
                # if the subsequent read failed. An unknown 'planned' mute
                # remains staff-only, as does any active sanction.
                if session.get("restriction_state","legacy") not in ("restricted","applied","legacy"):
                    await query.answer("Gate tertunda dan izin chat masih terkunci. Minta staff (operator/Founder) cek pembatasan Telegram; jangan ulangi mute/unmute.",show_alert=True);return
                from bot.moderation_service import _restore_permissions
                perms=await _restore_permissions(context.bot,chat_id,session.get("previous_permissions"))
                if not perms.can_send_messages:
                    await query.answer("Izin grup belum mengizinkan chat. Hubungi staff.",show_alert=True);return
                stage="pulihkan izin Telegram"
                await context.bot.restrict_chat_member(chat_id,user.id,perms,use_independent_chat_permissions=True)
            stage="cek akses setelah verifikasi"
            actual=await context.bot.get_chat_member(chat_id,user.id)
            if not text_access(actual):
                for attempt in range(2):
                    if not present(actual):break
                    await asyncio.sleep(.35)
                    actual=await context.bot.get_chat_member(chat_id,user.id)
                    if text_access(actual):break
            if not text_access(actual):
                await query.answer("Akses belum terbuka. Minta staff periksa izin bot.",show_alert=True);return
            if await active_sanction(conn,user.id):
                await query.answer("Ada proses moderasi. Hubungi staff.",show_alert=True);return
            stage="simpan Member ID"
            code,_=await ensure_registered(user,activate=True,telegram_status=actual.status)
            stage="selesaikan sesi"
            await conn.execute("""UPDATE verification_sessions SET completed_at=NOW(),restriction_state='completed'
                WHERE chat_id=$1 AND telegram_id=$2 AND nonce=$3 AND completed_at IS NULL""",chat_id,user.id,parts[1])
            await sync_membership(user.id,"Active")
    except Exception as exc:
        category=_gate_error_category(exc)
        logger.warning("Gate callback gagal stage=%s error=%s",stage,category)
        await _safe_join_log(context,f"<b>Verifikasi gagal</b> · {user.mention_html()}\nTahap: {html.escape(stage)}\nPenyebab: {html.escape(category)}")
        await query.answer(f"Verifikasi belum selesai ({stage}). Hubungi staff.",show_alert=True);return
    await query.answer("Verifikasi berhasil")
    try:
        await query.edit_message_text(f"Member ID: {code} · Akses terbuka. Selamat datang, {user.first_name}!")
    except Exception:pass
    await greetings.dispatch_greeting(context,chat_id,user,"welcome")
    await _safe_join_log(context,f"<b>Verifikasi</b> · {user.mention_html()} · <code>{html.escape(code)}</code>")


async def cancel_interactive_on_command(update,context):
    """Recognized or unknown PM commands end pending inputs, not saved drafts."""
    context.user_data.pop("mem_awaiting",None)
    context.user_data.pop("admin_awaiting",None)
    context.user_data.pop("member_code_compaction_preview",None)
    if context.user_data.get("unsent_draft"):
        context.user_data["unsent_draft"].pop("input",None)
        context.user_data["unsent_draft"].pop("previewed",None)


async def route_interactive_text_inputs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or update.effective_chat.type != "private" or not update.message:
        return
    # Documents are an opt-in Christmas input only. Do not intercept unrelated files.
    if getattr(update.message,"document",None):
        from bot.utils.panel_flow import flow_valid
        flow=flow_valid(context,"mem_awaiting",update.effective_chat.id)
        if flow and flow.get("kind") in {"christmas_photo","christmas_board_photo"} and await member_callbacks.handle_member_interactive_input(update,context):
            raise ApplicationHandlerStop()
        return
    if await menfess.handle_input(update,context):
        raise ApplicationHandlerStop()
    if update.message.text and context.user_data.get("admin_awaiting") and await dashboard.handle_admin_interactive_input(update, context):
        raise ApplicationHandlerStop()
    if context.user_data.get("mem_awaiting") and await member_callbacks.handle_member_interactive_input(update, context):
        raise ApplicationHandlerStop()


async def job_event_reminder_30m(context: ContextTypes.DEFAULT_TYPE) -> None:
    if db.POOL is None:
        return

    tz = ZoneInfo(settings.timezone)
    # No Telegram call can be made atomic with PostgreSQL. Reserve durably
    # before sending, and never blindly resend a delivery that may have landed.
    async with db.POOL.acquire() as conn:
        await conn.execute("""
            UPDATE events SET status='Completed'
            WHERE status IN ('Scheduled','Ongoing')
              AND event_time <= NOW() - INTERVAL '2 hours'
        """)
        await conn.execute("""
            UPDATE events SET status='Ongoing'
            WHERE status='Scheduled' AND event_time <= NOW()
        """)
        await conn.execute("""
            UPDATE notifications SET event_type='EVENT_REMINDER_UNCERTAIN'
            WHERE event_type='EVENT_REMINDER_PENDING'
              AND created_at < NOW()-INTERVAL '5 minutes'
        """)
        upcoming = await conn.fetch("""
            SELECT e.id FROM events e
            WHERE e.status='Scheduled' AND e.event_time > NOW()
              AND e.event_time <= NOW()+INTERVAL '30 minutes'
              AND NOT EXISTS (
                  SELECT 1 FROM notifications n
                  WHERE n.event_type IN ('EVENT_REMINDER','EVENT_REMINDER_PENDING',
                      'EVENT_REMINDER_UNCERTAIN','EVENT_REMINDER_FAILED')
                    AND n.payload=e.id::text
              )
            ORDER BY e.event_time ASC LIMIT 50
        """)

    for candidate in upcoming:
        eid = candidate["id"]
        async with db.POOL.acquire() as conn:
            async with conn.transaction():
                ev = await conn.fetchrow("""
                    SELECT id,title,description,event_time FROM events
                    WHERE id=$1 AND status='Scheduled'
                      AND event_time > NOW()
                      AND event_time <= NOW()+INTERVAL '30 minutes'
                    FOR UPDATE
                """, eid)
                if not ev:
                    continue
                existing = await conn.fetchval("""
                    SELECT id FROM notifications
                    WHERE event_type IN ('EVENT_REMINDER','EVENT_REMINDER_PENDING',
                        'EVENT_REMINDER_UNCERTAIN','EVENT_REMINDER_FAILED')
                      AND payload=$1 LIMIT 1
                """, str(eid))
                if existing:
                    continue
                notice_id = await conn.fetchval("""
                    INSERT INTO notifications(event_type,recipient_id,payload)
                    VALUES('EVENT_REMINDER_PENDING',$1,$2) RETURNING id
                """, settings.main_group_id, str(eid))

        local_time = ev["event_time"].astimezone(tz).strftime("%d %b %Y %H:%M")
        desc_line = f"• Detail: {html.escape(ev['description'][:1000])}\n" if ev["description"] and ev["description"] != "-" else ""
        reminder_text = (
            f"<b>{settings.circle_name} • EVENT REMINDER (30 MIN)</b>\n\n"
            f"• Agenda: <b>#{eid} {html.escape(ev['title'])}</b>\n"
            f"• Waktu Mulai: <code>{local_time} ({settings.timezone})</code>\n"
            f"{desc_line}Konfirmasi hadir: <code>/attendance {eid}</code>"
        )
        # Serialize send with staff cancellation. The claim above has already
        # committed, so an unavailable DB after delivery cannot create repeats.
        async with db.POOL.acquire() as conn:
            async with conn.transaction():
                current = await conn.fetchrow("""
                    SELECT id FROM events WHERE id=$1 AND status='Scheduled'
                      AND event_time>NOW() FOR UPDATE
                """, eid)
                outcome = "EVENT_REMINDER_FAILED"
                if current:
                    try:
                        await context.bot.send_message(
                            chat_id=settings.main_group_id,
                            text=reminder_text,
                            parse_mode="HTML",
                            read_timeout=15,
                            write_timeout=15,
                            connect_timeout=10,
                        )
                    except Exception as exc:
                        from telegram.error import BadRequest, Forbidden
                        if not isinstance(exc, (BadRequest, Forbidden)):
                            outcome = "EVENT_REMINDER_UNCERTAIN"
                        logger.warning("Reminder event #%s: %s (%s)", eid, outcome, type(exc).__name__)
                    else:
                        outcome = "EVENT_REMINDER"
                await conn.execute(
                    "UPDATE notifications SET event_type=$1 WHERE id=$2",
                    outcome, notice_id,
                )


async def job_daily_briefing(context: ContextTypes.DEFAULT_TYPE) -> None:
    if db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        enabled = (await get_dynamic_setting(conn, "auto_daily")) == "on"
        if not enabled:
            return

    tz = ZoneInfo(settings.timezone)
    day_index = datetime.now(tz).timetuple().tm_yday
    prompt_text = social._DAILY_PROMPTS[day_index % len(social._DAILY_PROMPTS)]
    quote_text = random.choice(social._QUOTES)

    try:
        await context.bot.send_message(
            chat_id=settings.main_group_id,
            text=(
                f"<b>{settings.circle_name} • MORNING BRIEFING</b>\n\n"
                f"<i>{html.escape(quote_text)}</i>\n\n"
                f"<b>Daily Prompt:</b>\n{html.escape(prompt_text)}"
            ),
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.error("Gagal mengirim Daily Briefing otomatis: %s", exc)


async def build_database_backup_buffer(conn) -> tuple[io.BytesIO, str, int]:
    tables = [
        "roles", "users", "memberships", "warnings", "moderation_logs",
        "reports", "filter_categories", "forbidden_words", "filter_exemptions",
        "filter_logs", "events", "attendance", "characters", "faceclaims",
        "rp_scenes", "announcements", "notifications", "bot_settings",
        "moderation_operations","rp_scene_participants","member_feedback","menfess_posts",
        "verification_sessions","christmas_board",
    ]
    snapshot: dict[str, list[dict]] = {}
    # Consistent read-only snapshot. Raw RP transcripts and live gate nonce
    # capabilities are deliberately excluded; JSON is not a full restore dump.
    async with conn.transaction(isolation="repeatable_read", readonly=True):
        for tbl in tables:
            if tbl == "rp_scenes":
                query = "SELECT id,chat_id,title,started_by,status,started_at,ended_at FROM rp_scenes ORDER BY 1 ASC"
            elif tbl == "verification_sessions":
                query = "SELECT chat_id,telegram_id,created_at,completed_at FROM verification_sessions ORDER BY 1,2"
            elif tbl == "christmas_board":
                query = "SELECT event_year,user_id,kind,shape,created_at,updated_at FROM christmas_board ORDER BY 1,2"
            else:
                query = f"SELECT * FROM {tbl} ORDER BY 1 ASC"
            rows = await conn.fetch(query)
            snapshot[tbl] = [dict(r) for r in rows]

    raw_json = json.dumps(snapshot, indent=2, default=str, ensure_ascii=False)
    buf = io.BytesIO(raw_json.encode("utf-8"))
    ts_label = datetime.now(ZoneInfo(settings.timezone)).strftime("%Y%m%d_%H%M")
    buf.name = f"{settings.circle_name.lower()}_backup_{ts_label}.json"
    return buf, ts_label, len(tables)


async def job_weekly_maintenance_and_backup(context: ContextTypes.DEFAULT_TYPE) -> None:
    if db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        days_limit = int(await get_dynamic_setting(conn, "inactive_days_limit") or "14")
        auto_backup = (await get_dynamic_setting(conn, "auto_backup")) == "on"

        # A quiet member is not an inactive membership. Report only; never
        # revoke access because someone hasn't chatted for a certain period.
        quiet_count = await conn.fetchval("""
            SELECT COUNT(*) FROM users u
            JOIN memberships m ON m.user_id=u.id
            JOIN roles r ON r.hierarchy_level=6 AND r.id=u.role_id
            WHERE m.status='Active'
              AND u.last_active <= NOW() - ($1 || ' days')::INTERVAL
        """, str(days_limit))
        if quiet_count:
            try:
                await context.bot.send_message(
                    chat_id=settings.log_group_id,
                    text=(f"<b>{settings.circle_name} • ACTIVITY REVIEW</b>\n\n"
                          f"{quiet_count} anggota aktif belum tercatat mengirim pesan "
                          f"selama ≥ {days_limit} hari. Akses anggota tidak diubah."),
                    parse_mode="HTML",
                )
            except Exception:
                pass

        if auto_backup:
            buf, ts_label, table_count = await build_database_backup_buffer(conn)
            caption = (
                f"<b>{settings.circle_name} • WEEKLY AUTO-BACKUP (PM)</b>\n\n"
                f"• Timestamp: <code>{ts_label} ({settings.timezone})</code>\n"
                f"• Cakupan: <b>{table_count} Tabel Database</b>\n"
                "• Snapshot JSON, bukan backup restore penuh. Transcript RP, token gate, foto/pesan mading dikecualikan; gunakan pg_dump untuk restore."
            )
            try:
                await context.bot.send_document(
                    chat_id=settings.owner_id,
                    document=buf,
                    caption=caption,
                    parse_mode="HTML",
                )
                await context.bot.send_message(
                    chat_id=settings.log_group_id,
                    text=(
                        f"<b>{settings.circle_name} • BACKUP DISPATCHED</b>\n"
                        f"Snapshot mingguan <code>{ts_label}</code> telah dikirim ke PM Co-Founder."
                    ),
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.error("Gagal mengirim auto-backup mingguan ke PM OWNER_ID: %s", exc)


async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    ref=secrets.token_hex(4)
    update_id=getattr(update,"update_id",None)
    logger.error("Unhandled update [%s] update=%s error=%s", ref,update_id,type(context.error).__name__)
    short_tb = html.escape(f"{type(context.error).__name__} · {ref}")
    if isinstance(update,Update):
        try:
            if update.callback_query:
                await update.callback_query.answer("Aksi belum selesai. Buka ulang panel atau hubungi staff.",show_alert=True)
            elif update.message and update.effective_chat and update.effective_chat.type=="private":
                await update.message.reply_text(f"Aksi belum selesai. Cek status sebelum mencoba lagi. Referensi: {ref}")
        except Exception:
            pass

    try:
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>{settings.circle_name} • SYSTEM ERROR</b>\n\n"
                f"<pre>{short_tb}</pre>"
            ),
            parse_mode="HTML",
        )
    except Exception:
        pass


async def ping_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text(
            f"<b>{settings.circle_name} SYSTEM:</b> ONLINE",
            parse_mode="HTML",
        )


_reconcile_cursor={False:0,True:0}


async def reconcile_restrictions(context):
    from bot.moderation_service import sync_actual_state
    if db.POOL is None:return
    # Independent cyclic keyset batches: a failing API target never starves
    # following members, and ordinary Active rows are sampled for missed events.
    for active,limit in ((False,60),(True,20)):
        async with db.POOL.acquire() as conn:
            rows=await conn.fetch("""SELECT u.id,u.telegram_id FROM users u
                LEFT JOIN memberships m ON m.user_id=u.id
                WHERE u.id>$1 AND (COALESCE(m.status,'Inactive')='Active')=$2
                ORDER BY u.id LIMIT $3""",_reconcile_cursor[active],active,limit)
        if not rows:
            _reconcile_cursor[active]=0
            continue
        for row in rows:
            _reconcile_cursor[active]=row["id"]
            try:await sync_actual_state(context.bot,row["telegram_id"],settings.main_group_id)
            except Exception:continue
        if len(rows)<limit:_reconcile_cursor[active]=0


async def on_startup(application) -> None:
    await db.init_db()
    # Fill only empty public bot profile fields. Never replace manual wording.
    try:
        bot=application.bot
        if not (await bot.get_my_short_description()).short_description:
            await bot.set_my_short_description("Ruthless, your place in the circle. Member identity · roleplay · community")
        if not (await bot.get_my_description()).description:
            await bot.set_my_description("Welcome to Ruthless.\n\nKenali circle, kelola identitas IC, cek agenda, dan temukan bantuan dalam satu tempat.\n\nTekan Start untuk masuk ke Member Hub.")
    except Exception:
        logger.warning("Bot profile copy could not be set; startup continues.")
    tz = ZoneInfo(settings.timezone)

    if application.job_queue is not None:
        application.job_queue.run_repeating(reconcile_restrictions,interval=300,first=20,name="restriction_reconcile")
        if christmas.seasonal():
            application.job_queue.run_repeating(christmas.scheduled_greeting,interval=30,first=5,name="christmas_greeting_2026")
        application.job_queue.run_repeating(
            job_event_reminder_30m,
            interval=60,
            first=10,
            name="event_30m_reminder",
        )
        application.job_queue.run_daily(
            job_daily_briefing,
            time=dt_time(hour=8, minute=0, tzinfo=tz),
            name="daily_morning_briefing",
        )
        application.job_queue.run_daily(
            job_weekly_maintenance_and_backup,
            time=dt_time(hour=0, minute=0, tzinfo=tz),
            days=(0,),
            name="weekly_maintenance_backup",
        )
        logger.info("Seluruh Scheduled Jobs aktif (Timezone: %s).", settings.timezone)

    logger.info("Sistem %s aktif.", settings.circle_name)


def main() -> None:
    app = (
        ApplicationBuilder()
        .token(settings.bot_token)
        .post_init(on_startup)
        .post_shutdown(lambda app: db.close_db())
        .build()
    )

    app.add_handler(TypeHandler(Update, enforce_allowed_groups), group=-1)
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.COMMAND, cancel_interactive_on_command), group=-2)

    # 01. MEMBER MANAGEMENT
    app.add_handler(CommandHandler("start", member.start_cmd))
    app.add_handler(CommandHandler("help", member.help_cmd))
    app.add_handler(CommandHandler("register", member.register_cmd))
    app.add_handler(CommandHandler("profile", member.profile_cmd))
    app.add_handler(CommandHandler("card", member.card_cmd))
    app.add_handler(CommandHandler("member", member.member_list_cmd))
    app.add_handler(CommandHandler("whois", member.whois_cmd))
    app.add_handler(CommandHandler("setname", member.setname_cmd))
    app.add_handler(CommandHandler("setbio", member.setbio_cmd))
    app.add_handler(CommandHandler("id", member.id_cmd))
    app.add_handler(CommandHandler("check", member.check_cmd))
    app.add_handler(CommandHandler("leave", member.leave_cmd))

    # 02. ADMIN & MODERATION SYSTEM
    app.add_handler(CommandHandler("warn", moderation.warn_cmd))
    app.add_handler(CommandHandler("warnings", moderation.warnings_cmd))
    app.add_handler(CommandHandler("unwarn", moderation.unwarn_cmd))
    app.add_handler(CommandHandler("mute", moderation.mute_cmd))
    app.add_handler(CommandHandler("unmute", moderation.unmute_cmd))
    app.add_handler(CommandHandler("kick", moderation.kick_cmd))
    app.add_handler(CommandHandler("ban", moderation.ban_cmd))
    app.add_handler(CommandHandler("unban", moderation.unban_cmd))
    app.add_handler(CommandHandler("purge", moderation.purge_cmd))
    app.add_handler(CommandHandler("pin", moderation.pin_cmd))
    app.add_handler(CommandHandler("lock", moderation.lock_cmd))
    app.add_handler(CommandHandler("unlock", moderation.unlock_cmd))
    app.add_handler(CommandHandler("slowmode", moderation.slowmode_cmd))
    app.add_handler(CommandHandler("report", moderation.report_cmd))
    app.add_handler(CommandHandler("logs", moderation.logs_cmd))

    # 03. FORBIDDEN WORDS DETECTION SYSTEM
    app.add_handler(CommandHandler("filter", filter_system.filter_toggle_cmd))
    app.add_handler(CommandHandler("filterstatus", filter_system.filterstatus_cmd))
    app.add_handler(CommandHandler("badwords", filter_system.badwords_cmd))
    app.add_handler(CommandHandler("addword", filter_system.addword_cmd))
    app.add_handler(CommandHandler("importwords", filter_system.importwords_cmd))
    app.add_handler(CommandHandler("delword", filter_system.delword_cmd))
    app.add_handler(CommandHandler("wordlist", filter_system.wordlist_cmd))
    app.add_handler(CommandHandler("filterlevel", filter_system.filterlevel_cmd))
    app.add_handler(CommandHandler("filteraction", filter_system.filteraction_cmd))
    app.add_handler(CommandHandler("filterexempt", filter_system.filterexempt_cmd))
    app.add_handler(CommandHandler("filterlogs", filter_system.filterlogs_cmd))
    app.add_handler(CommandHandler("resetfilter", filter_system.resetfilter_cmd))

    # 04. CIRCLE MANAGEMENT & GREETINGS (WELCOME / BYE / RULES)
    app.add_handler(CommandHandler("rules", circle.rules_cmd))
    app.add_handler(CommandHandler("setrules", circle.setrules_cmd))
    app.add_handler(CommandHandler("setwelcome", greetings.setwelcome_cmd))
    app.add_handler(CommandHandler("setbye", greetings.setbye_cmd))
    app.add_handler(CommandHandler("clearwelcome", greetings.clearwelcome_cmd))
    app.add_handler(CommandHandler("clearbye", greetings.clearbye_cmd))
    app.add_handler(CommandHandler("testwelcome", greetings.testwelcome_cmd))
    app.add_handler(CommandHandler("testbye", greetings.testbye_cmd))
    app.add_handler(CommandHandler("announcement", circle.announcement_cmd))
    app.add_handler(CommandHandler("broadcast", circle.broadcast_cmd))
    app.add_handler(CommandHandler("event", circle.event_cmd))
    app.add_handler(CommandHandler("events", circle.events_cmd))
    app.add_handler(CommandHandler("attendance", circle.attendance_cmd))
    app.add_handler(CommandHandler("inactive", circle.inactive_cmd))
    app.add_handler(CommandHandler("activity", circle.activity_cmd))
    app.add_handler(CommandHandler("staff", circle.staff_cmd))
    app.add_handler(CommandHandler("suggest", circle.suggest_cmd))
    app.add_handler(CommandHandler("complaint", circle.complaint_cmd))

    # 05. SOCIAL & INTERACTION SYSTEM
    app.add_handler(CommandHandler("daily", social.daily_cmd))
    app.add_handler(CommandHandler("question", social.question_cmd))
    app.add_handler(CommandHandler("truth", social.truth_cmd))
    app.add_handler(CommandHandler("dare", social.dare_cmd))
    app.add_handler(CommandHandler("poll", social.poll_cmd))
    app.add_handler(CommandHandler("vote", social.vote_cmd))
    app.add_handler(CommandHandler(["confess","menfess","unsent"], menfess.cmd))
    app.add_handler(CommandHandler("menfessaudit", menfess.audit_cmd))
    app.add_handler(CommandHandler("quote", social.quote_cmd))
    app.add_handler(CommandHandler("ship", social.ship_cmd))
    app.add_handler(CommandHandler("roast", social.roast_cmd))
    app.add_handler(CommandHandler("rank", social.rank_cmd))
    app.add_handler(CommandHandler("top", social.top_cmd))

    # 06. ROLEPLAY SYSTEM
    app.add_handler(CommandHandler("character", roleplay.character_cmd))
    app.add_handler(CommandHandler("mycharacter", roleplay.mycharacter_cmd))
    app.add_handler(CommandHandler("claim", roleplay.claim_cmd))
    app.add_handler(CommandHandler("unclaim", roleplay.unclaim_cmd))
    app.add_handler(CommandHandler("claims", roleplay.claims_cmd))
    app.add_handler(CommandHandler("plot", roleplay.plot_cmd))
    app.add_handler(CommandHandler("looking", roleplay.looking_cmd))
    app.add_handler(CommandHandler("starter", roleplay.starter_cmd))
    app.add_handler(CommandHandler("scene", roleplay.scene_cmd))
    app.add_handler(CommandHandler("relationship", roleplay.relationship_cmd))
    app.add_handler(CommandHandler("startscene", roleplay.startscene_cmd))
    app.add_handler(CommandHandler("endscene", roleplay.endscene_cmd))
    app.add_handler(CommandHandler("joinscene", roleplay.joinscene_cmd))
    app.add_handler(CommandHandler("leavescene", roleplay.leavescene_cmd))
    app.add_handler(CommandHandler("archive", roleplay.archive_cmd))

    # 07. NOTIFICATION SYSTEM & VERIFICATION GATE
    app.add_handler(ChatMemberHandler(track_chat_member_updates, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(verification_gate_callback, pattern=r"^vgate:"))

    # 08 & 09. INLINE BUTTON CALLBACKS
    app.add_handler(CommandHandler("dashboard", dashboard.dashboard_cmd))
    app.add_handler(CommandHandler("christmas", christmas.cmd))
    app.add_handler(CommandHandler(["mading","christmasboard"], christmas_board.cmd))
    app.add_handler(CommandHandler("rapikanid",member_codes.rapikanid_cmd))
    app.add_handler(CallbackQueryHandler(member_codes.rapikanid_callback,pattern=r"^compactid:"))
    app.add_handler(CallbackQueryHandler(member_callbacks.member_callback, pattern=r"^mem:"))
    app.add_handler(CallbackQueryHandler(dashboard.dashboard_callback, pattern=r"^dash:"))
    app.add_handler(CallbackQueryHandler(menfess.callback,pattern=r"^mf:"))

    # 10. SYSTEM & UTILITY
    app.add_handler(CommandHandler("ping", ping_cmd))
    app.add_handler(CommandHandler("status", utility.status_cmd))
    app.add_handler(CommandHandler("serverinfo", utility.serverinfo_cmd))
    app.add_handler(CommandHandler("botinfo", utility.botinfo_cmd))
    app.add_handler(CommandHandler("time", utility.time_cmd))
    app.add_handler(CommandHandler("backup", utility.backup_cmd))
    app.add_handler(CommandHandler("settings", utility.settings_cmd))
    app.add_handler(CommandHandler("setconfig", utility.setconfig_cmd))
    app.add_handler(CommandHandler("addadmin", utility.addadmin_cmd))
    app.add_handler(CommandHandler("setrole", utility.setrole_cmd))
    app.add_handler(CommandHandler("fixprofile", utility.fixprofile_cmd))

    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & (~filters.COMMAND) & (filters.TEXT | filters.PHOTO | filters.AUDIO | filters.Document.ALL), route_interactive_text_inputs),
        group=0,
    )
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & filters.UpdateType.MESSAGE & (~filters.COMMAND) & (filters.TEXT | filters.CAPTION | filters.ATTACHMENT),
            filter_system.monitor_group_messages,
        ),
        group=1,
    )
    app.add_handler(
        MessageHandler(
            (~filters.COMMAND) & (filters.TEXT | filters.CAPTION),
            roleplay.record_rp_scene_message,
        ),
        group=2,
    )

    app.add_error_handler(global_error_handler)

    logger.info("Memulai polling %s...", settings.circle_name)
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=False,
    )


if __name__ == "__main__":
    main()
