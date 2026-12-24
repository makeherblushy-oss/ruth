import html
import io
import json
import logging
import random
import traceback
import secrets
from telegram.ext import TypeHandler, ApplicationHandlerStop
from bot.lifecycle import ensure_registered, present, sync_membership, text_access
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
    circle,
    dashboard,
    filter_system,
    greetings,
    member,
    member_callbacks,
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


async def track_chat_member_updates(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cmu=update.chat_member
    if not cmu or not update.effective_chat or update.effective_chat.id!=settings.main_group_id or db.POOL is None:
        return
    old,new=cmu.old_chat_member,cmu.new_chat_member
    user=new.user
    if user.is_bot:
        return
    chat_id=settings.main_group_id
    if not present(old) and present(new):
        async with db.POOL.acquire() as conn:
            gate=(await get_dynamic_setting(conn,"verification_gate"))=="on"
        existing=await get_member_record(user.id)
        if existing and existing["status"]=="Banned":
            await _safe_join_log(context,f"{user.mention_html()} masuk kembali; status ban internal perlu ditinjau.")
            return
        if not existing and gate and not is_owner(user.id) and new.status!="administrator":
            nonce=secrets.token_hex(8)
            try:
                await context.bot.restrict_chat_member(chat_id,user.id,ChatPermissions.no_permissions(),
                    use_independent_chat_permissions=True)
                actual=await context.bot.get_chat_member(chat_id,user.id)
                if actual.status!="restricted" or getattr(actual,"can_send_messages",True):
                    raise RuntimeError("Gate restriction not verified")
                async with db.POOL.acquire() as conn:
                    await conn.execute("""INSERT INTO verification_sessions(chat_id,telegram_id,nonce)
                        VALUES($1,$2,$3) ON CONFLICT(chat_id,telegram_id) DO UPDATE SET
                        nonce=EXCLUDED.nonce,created_at=NOW(),completed_at=NULL""",chat_id,user.id,nonce)
                await context.bot.send_message(chat_id,
                    f"Hai, {user.mention_html()}. Verifikasi untuk mendapatkan Member ID dan membuka akses.",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Verifikasi & masuk",callback_data=f"vgate:{nonce}:{user.id}")]]),
                    parse_mode="HTML")
            except Exception:
                await _safe_join_log(context,f"Gate gagal untuk {user.mention_html()}. Periksa hak bot dan status anggota.")
                # Do not claim welcome or open access if restriction failed.
        else:
            code,_=await ensure_registered(user,activate=True,telegram_status=new.status)
            await greetings.dispatch_greeting(context,chat_id,user,"welcome")
            await _safe_join_log(context,f"<b>Member masuk</b> · {user.mention_html()} · <code>{html.escape(code)}</code>")
    elif present(old) and not present(new):
        async with db.POOL.acquire() as conn:
            await conn.execute("DELETE FROM verification_sessions WHERE chat_id=$1 AND telegram_id=$2",chat_id,user.id)
        await sync_membership(user.id,"Banned" if new.status=="kicked" else "Left")
        await greetings.dispatch_greeting(context,chat_id,user,"bye")
        await _safe_join_log(context,f"<b>Member keluar</b> · {user.mention_html()} ({html.escape(new.status)})")
    elif present(old) and present(new) and old.status!=new.status:
        existing=await get_member_record(user.id)
        if existing and new.status=="restricted":
            await sync_membership(user.id,"Restricted")
        elif existing and old.status=="restricted" and new.status in ("member","administrator"):
            await sync_membership(user.id,"Active")


async def verification_gate_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query=update.callback_query
    if not query or not query.data or not query.message or db.POOL is None:
        return
    parts=query.data.split(":")
    if len(parts)!=3 or not parts[2].isdigit() or query.from_user.id!=int(parts[2]) or query.message.chat_id!=settings.main_group_id:
        await query.answer("Tombol ini bukan untuk kamu.",show_alert=True)
        return
    user=query.from_user
    chat_id=settings.main_group_id
    async with db.POOL.acquire() as conn:
        session=await conn.fetchrow("""SELECT nonce,completed_at,created_at FROM verification_sessions
            WHERE chat_id=$1 AND telegram_id=$2""",chat_id,user.id)
    if not session or session["nonce"]!=parts[1] or session["completed_at"]:
        await query.answer("Tombol sudah tidak berlaku. Hubungi staff jika akses belum terbuka.",show_alert=True)
        return
    async with db.POOL.acquire() as conn:
        sanction=await conn.fetchval("""SELECT 1 FROM moderation_operations o
            JOIN verification_sessions v ON v.chat_id=o.chat_id AND v.telegram_id=o.telegram_id
            WHERE o.chat_id=$1 AND o.telegram_id=$2 AND o.created_at>=v.created_at
            AND o.action IN ('mute','ban') AND o.result IN ('pending','success','unknown')
            AND (o.expires_at IS NULL OR o.expires_at>NOW())
            AND NOT EXISTS (SELECT 1 FROM moderation_operations r WHERE r.chat_id=o.chat_id AND r.telegram_id=o.telegram_id
                AND r.id>o.id AND r.result='success' AND r.action IN ('unmute','unban')) LIMIT 1""",chat_id,user.id)
    if sanction:
        await query.answer("Ada proses moderasi. Hubungi staff.",show_alert=True);return
    record=await get_member_record(user.id)
    if record and record["status"] in ("Banned","Restricted"):
        await query.answer("Ada sanksi aktif. Hubungi staff.",show_alert=True)
        return
    try:
        actual=await context.bot.get_chat_member(chat_id,user.id)
        if not present(actual):
            await query.answer("Kamu bukan anggota aktif grup ini.",show_alert=True)
            return
        if actual.status=="restricted":
            await context.bot.restrict_chat_member(chat_id,user.id,ChatPermissions.all_permissions(),
                use_independent_chat_permissions=True)
        actual=await context.bot.get_chat_member(chat_id,user.id)
        if not text_access(actual):
            await query.answer("Akses belum terbuka. Minta staff periksa izin bot.",show_alert=True)
            return
        code,_=await ensure_registered(user,activate=True,telegram_status=actual.status)
        async with db.POOL.acquire() as conn:
            await conn.execute("""UPDATE verification_sessions SET completed_at=NOW()
                WHERE chat_id=$1 AND telegram_id=$2 AND nonce=$3 AND completed_at IS NULL""",chat_id,user.id,parts[1])
    except Exception:
        await query.answer("Verifikasi belum selesai. Coba lagi atau hubungi staff.",show_alert=True)
        return
    await query.answer("Verifikasi berhasil")
    try:
        await query.edit_message_text(f"Member ID: {code} · Akses terbuka. Selamat datang, {user.first_name}!")
    except Exception:
        pass
    await greetings.dispatch_greeting(context,chat_id,user,"welcome")
    await _safe_join_log(context,f"<b>Verifikasi</b> · {user.mention_html()} · <code>{html.escape(code)}</code>")


async def route_interactive_text_inputs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or update.effective_chat.type != "private":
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
    async with db.POOL.acquire() as conn:
        upcoming = await conn.fetch(
            """
            SELECT e.id, e.title, e.description, e.event_time
            FROM events e
            WHERE e.status='Scheduled' AND e.event_time > NOW()
              AND e.event_time <= NOW() + INTERVAL '30 minutes'
              AND NOT EXISTS (
                  SELECT 1
                  FROM notifications n
                  WHERE n.event_type = 'EVENT_REMINDER'
                    AND n.payload = e.id::text
              )
            ORDER BY e.event_time ASC
            """
        )

        for ev in upcoming:
            local_time = ev["event_time"].astimezone(tz).strftime("%d %b %Y %H:%M")
            desc_line = (
                f"• Detail: {html.escape(ev['description'])}\n"
                if ev["description"] and ev["description"] != "-"
                else ""
            )
            reminder_text = (
                f"<b>{settings.circle_name} • EVENT REMINDER (30 MIN)</b>\n\n"
                f"• Agenda: <b>#{ev['id']} {html.escape(ev['title'])}</b>\n"
                f"• Waktu Mulai: <code>{local_time} ({settings.timezone})</code>\n"
                f"{desc_line}\n"
                f"Konfirmasi kehadiran: <code>/attendance {ev['id']}</code>"
            )
            try:
                await context.bot.send_message(
                    chat_id=settings.main_group_id,
                    text=reminder_text,
                    parse_mode="HTML",
                )
                await conn.execute(
                    """
                    INSERT INTO notifications (event_type, recipient_id, payload)
                    VALUES ('EVENT_REMINDER', $1, $2)
                    """,
                    settings.main_group_id,
                    str(ev["id"]),
                )
            except Exception as exc:
                logger.error("Gagal mengirim reminder event #%s: %s", ev["id"], exc)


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
    ]
    snapshot: dict[str, list[dict]] = {}
    for tbl in tables:
        rows = await conn.fetch("SELECT id,chat_id,title,started_by,status,started_at,ended_at FROM rp_scenes ORDER BY 1 ASC" if tbl=="rp_scenes" else f"SELECT * FROM {tbl} ORDER BY 1 ASC")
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

        updated_rows = await conn.fetch(
            """
            UPDATE memberships m
            SET status = 'Inactive', updated_at = NOW()
            FROM users u
            JOIN roles r ON u.role_id = r.id
            WHERE m.user_id = u.id
              AND m.status = 'Active'
              AND r.hierarchy_level = 6
              AND u.last_active <= NOW() - ($1 || ' days')::INTERVAL
            RETURNING u.member_code, u.display_name
            """,
            str(days_limit),
        )

        if updated_rows:
            inact_list = "\n".join(
                [f"• <code>{r['member_code']}</code> — {html.escape(r['display_name'])}" for r in updated_rows]
            )
            try:
                await context.bot.send_message(
                    chat_id=settings.log_group_id,
                    text=(
                        f"<b>{settings.circle_name} • AUTO-INACTIVE AUDIT</b>\n\n"
                        f"Anggota tanpa aktivitas selama >= {days_limit} hari ditandai <b>Inactive</b>:\n\n"
                        f"{inact_list}"
                    ),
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
                "• Status: <i>Tersimpan otomatis ke PM Co-Founder.</i>"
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
    logger.error("Unhandled update: %s", type(context.error).__name__)
    short_tb = html.escape(type(context.error).__name__)
    if isinstance(update,Update):
        try:
            if update.callback_query:
                await update.callback_query.answer("Aksi belum selesai. Buka ulang panel atau hubungi staff.",show_alert=True)
            elif update.message and update.effective_chat and update.effective_chat.type=="private":
                await update.message.reply_text("Aksi belum selesai. Cek status sebelum mencoba lagi.")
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


async def reconcile_restrictions(context):
    from bot.moderation_service import sync_actual_state
    if db.POOL is None:return
    async with db.POOL.acquire() as conn:
        rows=await conn.fetch("""SELECT u.telegram_id FROM users u JOIN memberships m ON m.user_id=u.id
            WHERE m.status IN ('Restricted','Banned') ORDER BY m.updated_at LIMIT 100""")
    for row in rows:
        try:await sync_actual_state(context.bot,row["telegram_id"],settings.main_group_id)
        except Exception:continue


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
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.COMMAND, christmas.cancel_upload_on_command), group=-2)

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
        MessageHandler(filters.ChatType.PRIVATE & (~filters.COMMAND) & (filters.TEXT | filters.PHOTO | filters.AUDIO), route_interactive_text_inputs),
        group=0,
    )
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & (~filters.COMMAND) & (filters.TEXT | filters.CAPTION),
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
