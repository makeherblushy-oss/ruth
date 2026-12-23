import asyncio
import html
from datetime import datetime
from zoneinfo import ZoneInfo
from telegram import Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.dashboard import get_dynamic_setting, set_dynamic_setting
from bot.utils.permissions import log_moderation_action, require_member, require_role


@require_member
async def rules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        rules_text = await get_dynamic_setting(conn, "circle_rules")

    body = rules_text.strip() if rules_text and rules_text.strip() else (
        "1. Jaga etika, kedewasaan, dan saling menghormati antar anggota.\n"
        "2. Dilarang spam, tautan eksternal liar, promosi, atau ujaran kasar.\n"
        "3. Hormati batasan karakter (IC vs OOC) selama sesi roleplay berlangsung."
    )

    await update.message.reply_text(
        f"<b>{settings.circle_name} • PERATURAN RESMI</b>\n\n"
        f"{html.escape(body)}",
        parse_mode="HTML",
    )


@require_role("Head Administrator")
async def setrules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    raw_text = update.message.text or ""
    parts = raw_text.split(None, 1)
    new_rules = parts[1].strip() if len(parts) > 1 else ""

    if not new_rules and update.message.reply_to_message:
        new_rules = (
            update.message.reply_to_message.text
            or update.message.reply_to_message.caption
            or ""
        ).strip()

    if not new_rules:
        await update.message.reply_text(
            "<b>Format /setrules:</b>\n"
            "• <code>/setrules [Teks Peraturan Baru]</code>\n"
            "• Atau <b>reply</b> pesan teks peraturan panjang lalu ketik <code>/setrules</code>",
            parse_mode="HTML",
        )
        return

    async with db.POOL.acquire() as conn:
        await set_dynamic_setting(conn, "circle_rules", new_rules)

    await log_moderation_action(context, update.effective_user, "RULES_UPDATED")
    await update.message.reply_text(
        "<b>✅ PERATURAN DIPERBARUI</b>\n\n"
        "Peraturan resmi circle berhasil disimpan. Ketik <code>/rules</code> untuk melihat hasilnya.",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def announcement_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    raw_text = update.message.text or ""
    parts = raw_text.split(None, 1)
    payload = parts[1].strip() if len(parts) > 1 else ""

    if "|" not in payload:
        await update.message.reply_text(
            "<b>Format Pengumuman Resmi:</b>\n"
            "<code>/announcement Judul Pengumuman | Isi pesan pengumuman</code>",
            parse_mode="HTML",
        )
        return

    title, content = [s.strip() for s in payload.split("|", 1)]
    if not title or not content:
        await update.message.reply_text("Judul dan isi pengumuman tidak boleh kosong.")
        return

    actor_rec = context.user_data.get("member")
    creator_db_id = actor_rec["id"] if actor_rec else None

    async with db.POOL.acquire() as conn:
        ann_id = await conn.fetchval(
            """
            INSERT INTO announcements (title, content, created_by)
            VALUES ($1, $2, $3)
            RETURNING id
            """,
            title,
            content,
            creator_db_id,
        )

    formatted_msg = (
        f"<b>{settings.circle_name} • OFFICIAL ANNOUNCEMENT #{ann_id}</b>\n\n"
        f"<b>{html.escape(title)}</b>\n\n"
        f"{html.escape(content)}"
    )
    await context.bot.send_message(
        chat_id=settings.main_group_id,
        text=formatted_msg,
        parse_mode="HTML",
    )

    await log_moderation_action(
        context,
        update.effective_user,
        "ANNOUNCEMENT_POSTED",
        details=f"#{ann_id} {title[:60]}",
    )
    if update.effective_chat and update.effective_chat.id != settings.main_group_id:
        await update.message.reply_text(f"Pengumuman <b>#{ann_id}</b> telah dikirim ke grup utama.", parse_mode="HTML")


@require_role("Head Administrator")
async def broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    raw_text = update.message.text or ""
    parts = raw_text.split(None, 1)
    msg_body = parts[1].strip() if len(parts) > 1 else ""

    if not msg_body and update.message.reply_to_message:
        msg_body = (update.message.reply_to_message.text or "").strip()

    if not msg_body:
        await update.message.reply_text(
            "<b>Format DM Massal:</b>\n"
            "<code>/broadcast [Isi Pesan]</code> atau reply pesan lalu ketik <code>/broadcast</code>",
            parse_mode="HTML",
        )
        return

    async with db.POOL.acquire() as conn:
        targets = await conn.fetch(
            """
            SELECT u.telegram_id
            FROM users u
            LEFT JOIN memberships m ON m.user_id = u.id
            WHERE m.status = 'Active'
            """
        )

    sent_ok = 0
    sent_fail = 0
    formatted_dm = (
        f"<b>{settings.circle_name} • DIRECT BROADCAST</b>\n\n"
        f"{html.escape(msg_body)}"
    )

    for row in targets:
        try:
            await context.bot.send_message(
                chat_id=row["telegram_id"],
                text=formatted_dm,
                parse_mode="HTML",
            )
            sent_ok += 1
            await asyncio.sleep(0.05)
        except Exception:
            sent_fail += 1

    await log_moderation_action(
        context,
        update.effective_user,
        "DM_BROADCAST",
        details=f"Terkirim: {sent_ok}, Gagal: {sent_fail}",
    )
    await update.message.reply_text(
        f"<b>✅ BROADCAST SELESAI</b>\n\n"
        f"• Berhasil terkirim: <b>{sent_ok}</b>\n"
        f"• Gagal (belum /start PM): <b>{sent_fail}</b>",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def event_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    raw_text = update.message.text or ""
    parts = raw_text.split(None, 1)
    payload = parts[1].strip() if len(parts) > 1 else ""
    segments = [s.strip() for s in payload.split("|")]

    if len(segments) < 2 or not segments[0] or not segments[1]:
        await update.message.reply_text(
            f"<b>Format Buat Event ({settings.timezone}):</b>\n"
            "<code>/event YYYY-MM-DD HH:MM | Judul Event | Deskripsi Opsional</code>\n\n"
            "Contoh:\n<code>/event 2026-12-05 20:00 | Gathering Malam | Sesi diskusi &amp; RP bersama</code>",
            parse_mode="HTML",
        )
        return

    dt_str = segments[0]
    title = segments[1]
    description = segments[2] if len(segments) >= 3 and segments[2] else "-"

    try:
        tz = ZoneInfo(settings.timezone)
        naive_dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
        event_dt = naive_dt.replace(tzinfo=tz)
    except ValueError:
        await update.message.reply_text("Format waktu salah. Gunakan format: <code>YYYY-MM-DD HH:MM</code>", parse_mode="HTML")
        return

    actor_rec = context.user_data.get("member")
    creator_db_id = actor_rec["id"] if actor_rec else None

    if event_dt <= datetime.now(tz) or not title or len(title)>128:
        await update.message.reply_text("Event harus di masa depan; judul maksimal 128 karakter.")
        return
    async with db.POOL.acquire() as conn:
        ev_id = await conn.fetchval(
            """
            INSERT INTO events (title, description, event_time, created_by)
            VALUES ($1, $2, $3, $4)
            RETURNING id
            """,
            title,
            description,
            event_dt,
            creator_db_id,
        )

    await log_moderation_action(
        context,
        update.effective_user,
        "EVENT_CREATED",
        details=f"#{ev_id} {title} ({dt_str})",
    )
    await update.message.reply_text(
        f"<b>📅 EVENT BARU TERJADWAL</b>\n\n"
        f"• ID Event: <b>#{ev_id}</b>\n"
        f"• Judul: <b>{html.escape(title)}</b>\n"
        f"• Waktu: <code>{dt_str} ({settings.timezone})</code>\n"
        f"• Detail: {html.escape(description)}\n\n"
        f"Anggota dapat konfirmasi kehadiran via <code>/attendance {ev_id}</code>",
        parse_mode="HTML",
    )


@require_member
async def events_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    tz = ZoneInfo(settings.timezone)
    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT e.id, e.title, e.description, e.event_time, COUNT(a.id) AS hadir
            FROM events e
            LEFT JOIN attendance a ON a.event_id = e.id
            WHERE e.event_time >= NOW() - INTERVAL '2 hours' AND e.status='Scheduled'
            GROUP BY e.id, e.title, e.description, e.event_time
            ORDER BY e.event_time ASC
            LIMIT 8
            """
        )

    if not rows:
        await update.message.reply_text("Belum ada agenda event aktif saat ini.")
        return

    lines = []
    for r in rows:
        local_str = r["event_time"].astimezone(tz).strftime("%d %b %Y • %H:%M")
        lines.append(
            f"• <b>#{r['id']} {html.escape(r['title'])}</b>\n"
            f"  Waktu: <code>{local_str}</code> | Hadir: <b>{r['hadir']}</b>"
        )

    await update.message.reply_text(
        f"<b>{settings.circle_name} • AGENDA EVENT</b>\n\n"
        + "\n".join(lines)
        + "\n\n<i>Konfirmasi hadir: /attendance [ID_Event]</i>",
        parse_mode="HTML",
    )


@require_member
async def attendance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Format: <code>/attendance [ID_Event]</code>", parse_mode="HTML")
        return

    ev_id = int(context.args[0])
    member_rec = context.user_data["member"]

    async with db.POOL.acquire() as conn:
        ev = await conn.fetchrow("SELECT id, title FROM events WHERE id = $1 AND event_time>=NOW() AND status='Scheduled'", ev_id)
        if not ev:
            await update.message.reply_text(f"Event <b>#{ev_id}</b> tidak ditemukan.", parse_mode="HTML")
            return

        exists = await conn.fetchval(
            "SELECT id FROM attendance WHERE event_id = $1 AND user_id = $2",
            ev_id,
            member_rec["id"],
        )
        if exists:
            await update.message.reply_text(
                f"Kehadiran kamu untuk event <b>#{ev_id} {html.escape(ev['title'])}</b> sudah tercatat sebelumnya.",
                parse_mode="HTML",
            )
            return

        await conn.execute(
            "INSERT INTO attendance (event_id, user_id, status) VALUES ($1, $2, 'Present') ON CONFLICT(event_id,user_id) DO NOTHING",
            ev_id,
            member_rec["id"],
        )
        total_hadir = await conn.fetchval("SELECT COUNT(*) FROM attendance WHERE event_id = $1", ev_id)

    await update.message.reply_text(
        f"<b>✅ ABSENSI TERCATAT</b>\n\n"
        f"• Anggota: <code>{member_rec['member_code']}</code>\n"
        f"• Event: <b>#{ev_id} {html.escape(ev['title'])}</b>\n"
        f"• Total Konfirmasi Hadir: <b>{total_hadir}</b>",
        parse_mode="HTML",
    )


@require_role("Moderator")
async def inactive_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        days_limit = int(await get_dynamic_setting(conn, "inactive_days_limit") or "14")
        rows = await conn.fetch(
            """
            SELECT u.member_code, u.display_name, u.message_count, COALESCE(m.status, 'Active') AS status
            FROM users u
            LEFT JOIN memberships m ON m.user_id = u.id
            WHERE COALESCE(m.status, 'Active') = 'Inactive'
               OR (u.message_count = 0 AND u.joined_at <= NOW() - ($1 || ' days')::INTERVAL)
            ORDER BY u.id ASC
            LIMIT 20
            """,
            str(days_limit),
        )

    if not rows:
        await update.message.reply_text(f"Tidak ada anggota inaktif (batas audit: {days_limit} hari).")
        return

    lines = [
        f"• <code>{r['member_code']}</code> {html.escape(r['display_name'])} — <b>{r['status']}</b> ({r['message_count']} msg)"
        for r in rows
    ]
    await update.message.reply_text(
        f"<b>{settings.circle_name} • AUDIT ANGGOTA INAKTIF (&gt;= {days_limit} HARI)</b>\n\n"
        + "\n".join(lines),
        parse_mode="HTML",
    )


@require_member
async def activity_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        total_members = await conn.fetchval("SELECT COUNT(*) FROM users")
        active_members = await conn.fetchval(
            "SELECT COUNT(*) FROM memberships WHERE status = 'Active'"
        )
        inactive_members = await conn.fetchval(
            "SELECT COUNT(*) FROM memberships WHERE status = 'Inactive'"
        )
        total_messages = await conn.fetchval("SELECT COALESCE(SUM(message_count), 0) FROM users")
        top3 = await conn.fetch(
            "SELECT member_code, display_name, message_count FROM users ORDER BY message_count DESC, id ASC LIMIT 3"
        )

    top_lines = [
        f"<b>#{idx}</b> <code>{r['member_code']}</code> {html.escape(r['display_name'])} ({r['message_count']:,} pesan)"
        for idx, r in enumerate(top3, start=1)
    ] or ["• Belum ada data"]

    await update.message.reply_text(
        f"<b>{settings.circle_name} • RINGKASAN AKTIVITAS</b>\n\n"
        f"• Total Terdaftar: <b>{total_members}</b>\n"
        f"• Active: <b>{active_members}</b> | Inactive: <b>{inactive_members}</b>\n"
        f"• Akumulasi Pesan: <b>{total_messages:,}</b>\n\n"
        f"<b>Kontributor Teraktif:</b>\n" + "\n".join(top_lines),
        parse_mode="HTML",
    )


@require_member
async def staff_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT u.member_code, u.display_name, r.name AS role_name
            FROM users u
            JOIN roles r ON u.role_id = r.id
            WHERE r.hierarchy_level <= 5
            ORDER BY r.hierarchy_level ASC, u.id ASC
            """
        )

    lines = [
        f"• <b>{html.escape(r['role_name'])}</b>: <code>{r['member_code']}</code> {html.escape(r['display_name'])}"
        for r in rows
    ] or ["• Belum ada jajaran staff terdaftar."]

    await update.message.reply_text(
        f"<b>{settings.circle_name} • JAJARAN PENGURUS</b>\n\n" + "\n".join(lines),
        parse_mode="HTML",
    )


@require_member
async def suggest_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    if update.effective_chat.type != "private":
        await update.message.reply_text("Kirim melalui PM Ruthless supaya isinya tidak terlihat di grup.")
        return

    suggestion = " ".join(context.args).strip()
    if not suggestion:
        await update.message.reply_text("Format: <code>/suggest [Saran atau ide untuk circle]</code>", parse_mode="HTML")
        return

    if len(suggestion)>1000:
        await update.message.reply_text("Maksimal 1000 karakter.");return
    async with db.POOL.acquire() as conn:
        case_id=await conn.fetchval("INSERT INTO member_feedback(telegram_id,kind,body) VALUES($1,$2,$3) RETURNING id",update.effective_user.id,"suggestion",suggestion)
    member_rec = context.user_data["member"]
    try:
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>{settings.circle_name} • KOTAK SARAN</b>\n\n"
                f"• Pengirim: <code>{member_rec['member_code']}</code> (<b>{html.escape(member_rec['display_name'])}</b>)\n"
                f"• Isi Saran:\n<i>{html.escape(suggestion)}</i>"
            ),
            parse_mode="HTML",
        )
    except Exception:
        pass

    await update.message.reply_text(f"Saran #{case_id} tercatat. Staff dapat meninjaunya di panel.")


@require_member
async def complaint_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    if update.effective_chat.type != "private":
        await update.message.reply_text("Kirim melalui PM Ruthless supaya isinya tidak terlihat di grup.")
        return

    complaint_text = " ".join(context.args).strip()
    if not complaint_text:
        await update.message.reply_text("Format: <code>/complaint [Keluhan atau kendala yang dialami]</code>", parse_mode="HTML")
        return

    if len(complaint_text)>1000:
        await update.message.reply_text("Maksimal 1000 karakter.");return
    async with db.POOL.acquire() as conn:
        case_id=await conn.fetchval("INSERT INTO member_feedback(telegram_id,kind,body) VALUES($1,$2,$3) RETURNING id",update.effective_user.id,"complaint",complaint_text)
    member_rec = context.user_data["member"]
    try:
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>{settings.circle_name} • KELUHAN ANGGOTA</b>\n\n"
                f"• Pelapor: <code>{member_rec['member_code']}</code> (<b>{html.escape(member_rec['display_name'])}</b>)\n"
                f"• Detail Keluhan:\n<i>{html.escape(complaint_text)}</i>"
            ),
            parse_mode="HTML",
        )
    except Exception:
        pass

    await update.message.reply_text(f"Keluhan #{case_id} tercatat. Staff dapat melihat dan meninjaunya di panel.")
