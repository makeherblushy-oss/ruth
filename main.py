import html
import io
import json
import logging
import random
import traceback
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
    circle,
    dashboard,
    filter_system,
    member,
    moderation,
    roleplay,
    social,
    utility,
)
from bot.handlers.dashboard import get_dynamic_setting
from bot.utils.permissions import get_member_record

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
# Sembunyikan log HTTP mentah agar BOT_TOKEN tidak pernah tercetak di console Railway
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(settings.circle_name)


async def enforce_allowed_groups(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Keluar otomatis jika bot dimasukkan ke grup di luar ALLOWED_GROUP_IDS."""
    chat = update.effective_chat
    if not chat:
        return

    if chat.type != "private" and chat.id not in settings.allowed_group_ids:
        logger.warning("Akses ditolak dari grup tidak terdaftar (chat_id=%s)", chat.id)
        try:
            await context.bot.leave_chat(chat.id)
        except Exception as exc:
            logger.error("Gagal meninggalkan grup asing %s: %s", chat.id, exc)


async def track_chat_member_updates(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Section 07 + Verification Gate: Mengunci anggota baru hingga menekan tombol verifikasi."""
    cmu = update.chat_member
    if not cmu or not update.effective_chat:
        return

    if update.effective_chat.id != settings.main_group_id:
        return

    old_status = cmu.old_chat_member.status
    new_status = cmu.new_chat_member.status
    target_user = cmu.new_chat_member.user

    if target_user.is_bot:
        return

    # Anggota baru bergabung
    if old_status in ("left", "kicked") and new_status in ("member", "administrator"):
        gate_enabled = True
        if db.POOL is not None:
            async with db.POOL.acquire() as conn:
                gate_enabled = (await get_dynamic_setting(conn, "verification_gate")) == "on"

        existing_member = await get_member_record(target_user.id)

        # Jika Verification Gate aktif dan user belum terdaftar, batasi pesan hingga klik tombol verifikasi
        if gate_enabled and not existing_member and target_user.id != settings.owner_id:
            try:
                await context.bot.restrict_chat_member(
                    chat_id=settings.main_group_id,
                    user_id=target_user.id,
                    permissions=ChatPermissions(can_send_messages=False),
                )
            except Exception:
                pass

            verify_kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "✔ Verify Identity & Unlock Access",
                            callback_data=f"vgate:verify:{target_user.id}",
                        )
                    ]
                ]
            )
            await context.bot.send_message(
                chat_id=settings.main_group_id,
                text=(
                    f"<b>[{settings.circle_name} — SECURITY VERIFICATION GATE]</b>\n"
                    f"Selamat datang, {target_user.mention_html()}.\n"
                    "Akses kirim pesan dikunci sementara untuk mencegah akun bot/spam.\n\n"
                    "Tekan tombol di bawah ini untuk membuka akses dan ketik <code>/register</code>."
                ),
                reply_markup=verify_kb,
                parse_mode="HTML",
            )
        else:
            await context.bot.send_message(
                chat_id=settings.main_group_id,
                text=(
                    f"<b>[{settings.circle_name} — NEW ARRIVAL]</b>\n"
                    f"Selamat datang, {target_user.mention_html()}.\n"
                    "Ketik <code>/register</code> untuk mengaktifkan identitas dan kartu anggota."
                ),
                parse_mode="HTML",
            )

        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>[{settings.circle_name} — JOIN LOG]</b>\n"
                f"User: {target_user.mention_html()} (<code>{target_user.id}</code>)\n"
                f"Gate Active: <b>{'YES' if gate_enabled else 'NO'}</b>"
            ),
            parse_mode="HTML",
        )

    # Anggota keluar / dikeluarkan
    elif old_status in ("member", "administrator", "restricted") and new_status in ("left", "kicked"):
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>[{settings.circle_name} — DEPARTURE LOG]</b>\n"
                f"User: {html.escape(target_user.full_name)} (<code>{target_user.id}</code>)\n"
                f"Status: <b>{new_status.upper()}</b>"
            ),
            parse_mode="HTML",
        )


async def verification_gate_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Membuka pembatasan chat ketika anggota baru menekan tombol verifikasi miliknya."""
    query = update.callback_query
    if not query or not query.from_user or not query.data:
        return

    parts = query.data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        return

    allowed_user_id = int(parts[2])
    if query.from_user.id != allowed_user_id:
        await query.answer("Tombol verifikasi ini hanya untuk anggota yang bersangkutan.", show_alert=True)
        return

    await query.answer("Verifikasi berhasil! Silakan ketik /register.")
    try:
        await context.bot.restrict_chat_member(
            chat_id=settings.main_group_id,
            user_id=allowed_user_id,
            permissions=ChatPermissions(
                can_send_messages=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            ),
        )
    except Exception:
        pass

    await query.edit_message_text(
        f"<b>[{settings.circle_name} — IDENTITY VERIFIED]</b>\n"
        f"{query.from_user.mention_html()} telah lolos pemeriksaan awal.\n"
        "Langkah berikutnya: ketik <code>/register [Nama Panggilan]</code> untuk mencetak Digital Member Card.",
        parse_mode="HTML",
    )


# ==============================================================================
# SCHEDULED JOBS (JOBQUEUE)
# ==============================================================================


async def job_event_reminder_30m(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Mengirim pengingat otomatis 30 menit sebelum event dimulai ke MAIN_GROUP_ID."""
    if db.POOL is None:
        return

    tz = ZoneInfo(settings.timezone)
    async with db.POOL.acquire() as conn:
        upcoming = await conn.fetch(
            """
            SELECT e.id, e.title, e.description, e.event_time
            FROM events e
            WHERE e.event_time > NOW()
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
                f"<b>[{settings.circle_name} — EVENT REMINDER (30 MIN)]</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"• Agenda: <b>#{ev['id']} {html.escape(ev['title'])}</b>\n"
                f"• Waktu Mulai: <code>{local_time} ({settings.timezone})</code>\n"
                f"{desc_line}\n"
                f"Konfirmasi kehadiran dengan ketik <code>/attendance {ev['id']}</code>"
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
    """Mengirim Daily Prompt & Quote otomatis pukul 08:00 sesuai TIMEZONE (jika auto_daily = on)."""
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
                f"<b>[{settings.circle_name} — MORNING BRIEFING]</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"<i>{html.escape(quote_text)}</i>\n\n"
                f"<b>Daily Prompt:</b>\n{html.escape(prompt_text)}"
            ),
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.error("Gagal mengirim Daily Briefing otomatis: %s", exc)


async def job_weekly_maintenance_and_backup(context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Job mingguan (Minggu pukul 00:00):
    1. Menandai anggota non-staff dengan 0 pesan & umur akun >= inactive_days_limit menjadi Inactive.
    2. Mengirim snapshot JSON backup database ke LOG_GROUP_ID jika auto_backup = on.
    """
    if db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        days_limit = int(await get_dynamic_setting(conn, "inactive_days_limit") or "14")
        auto_backup = (await get_dynamic_setting(conn, "auto_backup")) == "on"

        # 1. Auto-Inactive Tracker
        updated_rows = await conn.fetch(
            """
            UPDATE memberships m
            SET status = 'Inactive', updated_at = NOW()
            FROM users u
            JOIN roles r ON u.role_id = r.id
            WHERE m.user_id = u.id
              AND m.status = 'Active'
              AND r.hierarchy_level = 6
              AND u.message_count = 0
              AND u.joined_at <= NOW() - ($1 || ' days')::INTERVAL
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
                        f"<b>[{settings.circle_name} — AUTO-INACTIVE AUDIT]</b>\n"
                        f"Anggota tanpa aktivitas selama &gt;= {days_limit} hari ditandai <b>Inactive</b>:\n\n"
                        f"{inact_list}"
                    ),
                    parse_mode="HTML",
                )
            except Exception:
                pass

        # 2. Scheduled Auto-Backup
        if auto_backup:
            tables = [
                "roles",
                "users",
                "memberships",
                "warnings",
                "filter_categories",
                "forbidden_words",
                "filter_exemptions",
                "events",
                "characters",
                "faceclaims",
                "announcements",
                "bot_settings",
            ]
            snapshot: dict[str, list[dict]] = {}
            for tbl in tables:
                rows = await conn.fetch(f"SELECT * FROM {tbl} ORDER BY 1 ASC")
                snapshot[tbl] = [dict(r) for r in rows]

            raw_json = json.dumps(snapshot, indent=2, default=str, ensure_ascii=False)
            buf = io.BytesIO(raw_json.encode("utf-8"))
            ts_label = datetime.now(ZoneInfo(settings.timezone)).strftime("%Y%m%d_%H%M")
            buf.name = f"{settings.circle_name.lower()}_auto_backup_{ts_label}.json"

            try:
                await context.bot.send_document(
                    chat_id=settings.log_group_id,
                    document=buf,
                    caption=(
                        f"<b>[{settings.circle_name} — WEEKLY AUTO-BACKUP]</b>\n"
                        f"Timestamp: <code>{ts_label} ({settings.timezone})</code>"
                    ),
                    parse_mode="HTML",
                )
            except Exception as exc:
                logger.error("Gagal mengirim auto-backup mingguan: %s", exc)


async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled exception pada update:", exc_info=context.error)
    tb_lines = traceback.format_exception(None, context.error, context.error.__traceback__)
    short_tb = html.escape("".join(tb_lines[-3:])[:800])

    try:
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>[{settings.circle_name} — SYSTEM ERROR]</b>\n"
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


async def on_startup(application) -> None:
    await db.init_db()
    tz = ZoneInfo(settings.timezone)

    if application.job_queue is not None:
        # 1. Event Reminder setiap 60 detik
        application.job_queue.run_repeating(
            job_event_reminder_30m,
            interval=60,
            first=10,
            name="event_30m_reminder",
        )
        # 2. Morning Briefing setiap pukul 08:00 waktu lokal
        application.job_queue.run_daily(
            job_daily_briefing,
            time=dt_time(hour=8, minute=0, tzinfo=tz),
            name="daily_morning_briefing",
        )
        # 3. Weekly Auto-Inactive & Auto-Backup setiap Minggu pukul 00:00 (days=(0,) = Sunday di PTB)
        application.job_queue.run_daily(
            job_weekly_maintenance_and_backup,
            time=dt_time(hour=0, minute=0, tzinfo=tz),
            days=(0,),
            name="weekly_maintenance_backup",
        )
        logger.info("Seluruh Scheduled Jobs aktif (Timezone: %s).", settings.timezone)

    logger.info("Sistem %s aktif. Seluruh 16 tabel PostgreSQL & 8 modul siap.", settings.circle_name)


def main() -> None:
    app = (
        ApplicationBuilder()
        .token(settings.bot_token)
        .post_init(on_startup)
        .build()
    )

    # Prioritas -1: Blokir grup di luar daftar ALLOWED_GROUP_IDS
    app.add_handler(MessageHandler(filters.ALL, enforce_allowed_groups), group=-1)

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

    # 04. CIRCLE MANAGEMENT
    app.add_handler(CommandHandler("rules", circle.rules_cmd))
    app.add_handler(CommandHandler("setrules", circle.setrules_cmd))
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
    app.add_handler(CommandHandler("confess", social.confess_cmd))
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
    app.add_handler(CommandHandler("archive", roleplay.archive_cmd))

    # 07. NOTIFICATION SYSTEM & VERIFICATION GATE
    app.add_handler(ChatMemberHandler(track_chat_member_updates, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(verification_gate_callback, pattern=r"^vgate:"))

    # 09. ADMIN DASHBOARD (Command + Inline Keyboard Callback)
    app.add_handler(CommandHandler("dashboard", dashboard.dashboard_cmd))
    app.add_handler(CallbackQueryHandler(dashboard.dashboard_callback, pattern=r"^dash:"))

    # 10. SYSTEM & UTILITY
    app.add_handler(CommandHandler("ping", ping_cmd))
    app.add_handler(CommandHandler("status", utility.status_cmd))
    app.add_handler(CommandHandler("serverinfo", utility.serverinfo_cmd))
    app.add_handler(CommandHandler("botinfo", utility.botinfo_cmd))
    app.add_handler(CommandHandler("time", utility.time_cmd))
    app.add_handler(CommandHandler("backup", utility.backup_cmd))
    app.add_handler(CommandHandler("settings", utility.settings_cmd))
    app.add_handler(CommandHandler("setconfig", utility.setconfig_cmd))
    app.add_handler(CommandHandler("setrole", utility.setrole_cmd))

    # Group 1: Auto-Moderation & Forbidden Words Watcher
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & (~filters.COMMAND) & (filters.TEXT | filters.CAPTION),
            filter_system.monitor_group_messages,
        ),
        group=1,
    )

    # Group 2: RP Scene Transcript Recorder (aktif hanya jika /startscene dipanggil)
    app.add_handler(
        MessageHandler(
            (~filters.COMMAND) & (filters.TEXT | filters.CAPTION),
            roleplay.record_rp_scene_message,
        ),
        group=2,
    )

    # Global Error Handler
    app.add_error_handler(global_error_handler)

    logger.info("Memulai polling %s...", settings.circle_name)
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    main()
