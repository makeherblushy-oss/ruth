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

    body = rules_text or (
        "1. Jaga etika, kedewasaan, dan saling menghormati antar anggota.\n"
        "2. Dilarang mengirim spam, tautan eksternal liar, atau ujaran kasar.\n"
        "3. Hormati batas karakter (IC vs OOC) saat sesi roleplay berlangsung.\n"
        "4. Ikuti seluruh arahan dan keputusan jajaran Staff."
    )
    await update.message.reply_text(
        f"<b>{settings.circle_name} • CIRCLE RULES</b>\n\n{html.escape(body)}",
        parse_mode="HTML",
    )


@require_role("Head Administrator")
async def setrules_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    new_rules = " ".join(context.args).strip()
    if not new_rules:
        await update.message.reply_text(
            "Format: <code>/setrules [Teks Peraturan Baru]</code>",
            parse_mode="HTML",
        )
        return

    async with db.POOL.acquire() as conn:
        await set_dynamic_setting(conn, "circle_rules", new_rules)

    await log_moderation_action(context, update.effective_user, "RULES_UPDATED")
    await update.message.reply_text("Peraturan resmi circle berhasil diperbarui.")


@require_role("Administrator")
async def announcement_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    raw = " ".join(context.args).strip()
    if "|" not in raw:
        await update.message.reply_text(
            "Format: <code>/announcement Judul Pengumuman | Isi Pengumuman</code>",
            parse_mode="HTML",
        )
        return

    title, body = [p.strip() for p in raw.split("|", 1)]
    if not title or not body:
        await update.message.reply_text("Judul dan isi pengumuman tidak boleh kosong.")
        return

    async with db.POOL.acquire() as conn:
        ann_id = await conn.fetchval(
            """
            INSERT INTO announcements (title, body, created_by)
            VALUES ($1, $2, $3)
            RETURNING id
            """,
            title,
            body,
            update.effective_user.id,
        )

    text = (
        f"<b>{settings.circle_name} • OFFICIAL ANNOUNCEMENT #{ann_id}</b>\n\n"
        f"<b>{html.escape(title.upper())}</b>\n\n"
        f"{html.escape(body)}"
    )
    try:
        sent = await context.bot.send_message(
            chat_id=settings.main_group_id,
            text=text,
            parse_mode="HTML",
        )
        await context.bot.pin_chat_message(
            chat_id=settings.main_group_id,
            message_id=sent.message_id,
            disable_notification=False,
        )
    except Exception as exc:
        await update.message.reply_text(f"Gagal mengirim ke grup utama: {html.escape(str(exc))}", parse_mode="HTML")
        return

    await log_moderation_action(context, update.effective_user, f"ANNOUNCEMENT #{ann_id}", details=title)
    await update.message.reply_text(f"Pengumuman <b>#{ann_id}</b> berhasil diterbitkan dan di-pin.", parse_mode="HTML")


@require_role("Head Administrator")
async def broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    msg_body = " ".join(context.args).strip()
    if not msg_body:
        await update.message.reply_text("Format: <code>/broadcast [Isi Pesan DM Massal]</code>", parse_mode="HTML")
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT u.telegram_id
            FROM users u
            LEFT JOIN memberships m ON m.user_id = u.id
            WHERE COALESCE(m.status, 'Active') = 'Active'
            """
        )

    sent_ok = 0
    for r in rows:
        try:
            await context.bot.send_message(
                chat_id=r["telegram_id"],
                text=(
                    f"<b>{settings.circle_name} • DIRECT DISPATCH</b>\n\n"
                    f"{html.escape(msg_body)}"
                ),
                parse_mode="HTML",
            )
            sent_ok += 1
        except Exception:
            continue

    await log_moderation_action(
        context,
        update.effective_user,
        "DM_BROADCAST",
        details=f"Terkirim ke {sent_ok}/{len(rows)} member.",
    )
    await update.message.reply_text(
        f"Broadcast selesai. Berhasil dikirim ke <b>{sent_ok}/{len(rows)}</b> anggota aktif.",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def event_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    raw = " ".join(context.args).strip()
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) < 2:
        await update.message.reply_text(
            "Format: <code>/event YYYY-MM-DD HH:MM | Judul Agenda | Deskripsi Opsional</code>\n"
            "Contoh: <code>/event 2026-12-05 20:30 | Midnight Gala | Dresscode hitam</code>",
            parse_mode="HTML",
        )
        return

    tz = ZoneInfo(settings.timezone)
    try:
        naive_dt = datetime.strptime(parts[0], "%Y-%m-%d %H:%M")
        event_dt = naive_dt.replace(tzinfo=tz)
    except ValueError:
        await update.message.reply_text("Format tanggal salah. Gunakan <code>YYYY-MM-DD HH:MM</code>.", parse_mode="HTML")
        return

    title = parts[1][:120]
    desc = parts[2] if len(parts) >= 3 else "-"

    async with db.POOL.acquire() as conn:
        ev_id = await conn.fetchval(
            """
            INSERT INTO events (title, description, event_time, created_by)
            VALUES ($1, $2, $3, $4)
            RETURNING id
            """,
            title,
            desc,
            event_dt,
            update.effective_user.id,
        )

    await update.message.reply_text(
        f"<b>{settings.circle_name} • EVENT SCHEDULED #{ev_id}</b>\n\n"
        f"• Agenda: <b>{html.escape(title)}</b>\n"
        f"• Waktu: <code>{event_dt.strftime('%d %b %Y %H:%M')} ({settings.timezone})</code>\n"
        f"• Detail: {html.escape(desc)}\n\n"
        f"Konfirmasi kehadiran: <code>/attendance {ev_id}</code>",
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
            SELECT e.id, e.title, e.event_time, COUNT(a.id) AS hadir
            FROM events e
            LEFT JOIN attendance a ON a.event_id = e.id
            WHERE e.event_time >= NOW() - INTERVAL '12 hours'
            GROUP BY e.id, e.title, e.event_time
            ORDER BY e.event_time ASC
            LIMIT 10
            """
        )

    if not rows:
        await update.message.reply_text("Belum ada jadwal event mendatang.")
        return

    lines = [f"<b>{settings.circle_name} • UPCOMING EVENTS</b>\n"]
    for r in rows:
        t_str = r["event_time"].astimezone(tz).strftime("%d %b %H:%M")
        lines.append(
            f"• <b>#{r['id']} {html.escape(r['title'])}</b>\n"
            f"  Waktu: <code>{t_str}</code> • Hadir: <b>{r['hadir']}</b> (<code>/attendance {r['id']}</code>)"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


@require_member
async def attendance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Format: <code>/attendance [ID Event]</code>", parse_mode="HTML")
        return

    ev_id = int(context.args[0])
    member = context.user_data["member"]

    async with db.POOL.acquire() as conn:
        ev_title = await conn.fetchval("SELECT title FROM events WHERE id = $1", ev_id)
        if not ev_title:
            await update.message.reply_text(f"Event <b>#{ev_id}</b> tidak ditemukan.", parse_mode="HTML")
            return

        await conn.execute(
            """
            INSERT INTO attendance (event_id, user_id)
            VALUES ($1, $2)
            ON CONFLICT (event_id, user_id) DO NOTHING
            """,
            ev_id,
            member["id"],
        )

    await update.message.reply_text(
        f"Kehadiran <code>{member['member_code']}</code> tercatat untuk agenda <b>#{ev_id} {html.escape(ev_title)}</b>.",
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
            SELECT u.member_code, u.display_name, u.message_count, u.last_active
            FROM users u
            LEFT JOIN memberships m ON m.user_id = u.id
            WHERE COALESCE(m.status, 'Active') != 'Banned'
              AND (u.last_active IS NULL OR u.last_active <= NOW() - ($1 || ' days')::INTERVAL)
            ORDER BY u.last_active ASC NULLS FIRST
            LIMIT 25
            """,
            str(days_limit),
        )

    if not rows:
        await update.message.reply_text(f"Seluruh anggota aktif dalam {days_limit} hari terakhir.")
        return

    lines = [f"<b>{settings.circle_name} • INACTIVE AUDIT (&gt;= {days_limit} Hari)</b>\n"]
    for r in rows:
        last_str = r["last_active"].strftime("%d/%m") if r["last_active"] else "Belum pernah"
        lines.append(
            f"• <code>{r['member_code']}</code> {html.escape(r['display_name'])} — "
            f"Terakhir: {last_str} ({r['message_count']} msg)"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


@require_member
async def activity_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    member = context.user_data["member"]
    async with db.POOL.acquire() as conn:
        rank_pos = await conn.fetchval(
            "SELECT COUNT(*) + 1 FROM users WHERE message_count > $1",
            member["message_count"],
        )

    await update.message.reply_text(
        f"<b>{settings.circle_name} • ACTIVITY METRIC</b>\n\n"
        f"• Member ID: <code>{member['member_code']}</code>\n"
        f"• Total Pesan: <b>{member['message_count']:,}</b>\n"
        f"• Peringkat Keaktifan: <b>#{rank_pos}</b>",
        parse_mode="HTML",
    )


@require_member
async def staff_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT u.member_code, u.display_name, u.username, r.name AS role_name
            FROM users u
            JOIN roles r ON u.role_id = r.id
            WHERE r.hierarchy_level <= 5
            ORDER BY r.hierarchy_level ASC, u.id ASC
            """
        )

    if not rows:
        await update.message.reply_text("Belum ada daftar staff terdaftar.")
        return

    lines = [f"<b>{settings.circle_name} • EXECUTIVE STAFF</b>\n"]
    for r in rows:
        uname = f" (@{r['username']})" if r["username"] else ""
        lines.append(
            f"• <b>{html.escape(r['role_name'])}</b>: <code>{r['member_code']}</code> "
            f"{html.escape(r['display_name'])}{uname}"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


@require_member
async def suggest_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    suggestion = " ".join(context.args).strip()
    if not suggestion:
        await update.message.reply_text("Format: <code>/suggest [Ide atau Saran untuk Circle]</code>", parse_mode="HTML")
        return

    member = context.user_data["member"]
    try:
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>{settings.circle_name} • MEMBER SUGGESTION</b>\n\n"
                f"• Dari: <code>{member['member_code']}</code> ({html.escape(member['display_name'])})\n"
                f"• Saran: {html.escape(suggestion)}"
            ),
            parse_mode="HTML",
        )
    except Exception:
        pass

    await update.message.reply_text("Saran lu sudah diteruskan ke jajaran Staff.")


@require_member
async def complaint_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    complaint = " ".join(context.args).strip()
    if not complaint:
        await update.message.reply_text("Format: <code>/complaint [Keluhan atau Kendala]</code>", parse_mode="HTML")
        return

    member = context.user_data["member"]
    try:
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>{settings.circle_name} • MEMBER COMPLAINT</b>\n\n"
                f"• Dari: <code>{member['member_code']}</code> ({html.escape(member['display_name'])})\n"
                f"• Keluhan: {html.escape(complaint)}"
            ),
            parse_mode="HTML",
        )
    except Exception:
        pass

    await update.message.reply_text("Keluhan lu telah dicatat dan diteruskan ke Staff.")
