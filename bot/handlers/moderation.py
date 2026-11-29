import html
from datetime import datetime, timedelta, timezone
from telegram import ChatPermissions, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.utils.permissions import (
    is_owner,
    log_moderation_action,
    require_member,
    require_role,
    resolve_target_member,
)


def _can_moderate(actor_tg_id: int, actor_level: int, target_record) -> bool:
    if is_owner(actor_tg_id):
        return not is_owner(target_record["telegram_id"])
    if is_owner(target_record["telegram_id"]):
        return False
    target_level = target_record["hierarchy_level"] or 6
    return actor_level < target_level


def _parse_duration_minutes(token: str | None, default_min: int) -> tuple[int, bool]:
    if not token:
        return default_min, False
    t = token.lower().strip()
    try:
        if t.endswith("m") and t[:-1].isdigit():
            return max(1, int(t[:-1])), True
        if t.endswith("h") and t[:-1].isdigit():
            return max(1, int(t[:-1]) * 60), True
        if t.endswith("d") and t[:-1].isdigit():
            return max(1, int(t[:-1]) * 1440), True
        if t.isdigit():
            return max(1, int(t)), True
    except ValueError:
        pass
    return default_min, False


@require_role("Moderator")
async def warn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    actor = update.effective_user
    actor_member = context.user_data["member"]
    target = await resolve_target_member(update, context.args)
    if not target:
        await update.message.reply_text(
            f"Target tidak ditemukan. Balas pesan anggota atau ketik:\n"
            f"<code>/warn @username [alasan]</code> atau <code>/warn {settings.member_id_prefix}-0002 [alasan]</code>",
            parse_mode="HTML",
        )
        return

    if not _can_moderate(actor.id, actor_member["hierarchy_level"], target):
        await update.message.reply_text("Tidak dapat memberi warning pada jabatan yang setara atau lebih tinggi.")
        return

    reason_args = context.args if update.message.reply_to_message else context.args[1:]
    reason = " ".join(reason_args).strip() or "Pelanggaran standar tata tertib circle."

    async with db.POOL.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO warnings (user_id, issued_by, category, level, reason)
            VALUES ($1, $2, 'Manual Moderation', 2, $3)
            """,
            target["id"],
            actor.id,
            reason,
        )
        warn_total = await conn.fetchval(
            "SELECT COUNT(*) FROM warnings WHERE user_id = $1 AND active = TRUE",
            target["id"],
        )

    await log_moderation_action(
        context,
        actor,
        "MEMBER_WARNED",
        target_tg_id=target["telegram_id"],
        details=f"{target['member_code']} ({warn_total}/{settings.max_warnings}) | {reason}",
    )

    msg = (
        f"<b>{settings.circle_name} • WARNING ISSUED</b>\n\n"
        f"• Target: <code>{target['member_code']}</code> (<b>{html.escape(target['display_name'])}</b>)\n"
        f"• Akumulasi: <b>{warn_total}/{settings.max_warnings}</b>\n"
        f"• Alasan: {html.escape(reason)}"
    )
    if int(warn_total or 0) >= settings.max_warnings:
        msg += "\n\n<i>Batas maksimal warning tercapai. Disarankan tindakan /mute atau /kick.</i>"

    await update.message.reply_text(msg, parse_mode="HTML")


@require_member
async def warnings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    target = await resolve_target_member(update, context.args) or context.user_data["member"]
    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, category, level, reason, created_at
            FROM warnings
            WHERE user_id = $1 AND active = TRUE
            ORDER BY created_at DESC
            LIMIT 15
            """,
            target["id"],
        )

    if not rows:
        await update.message.reply_text(
            f"<code>{target['member_code']}</code> tidak memiliki catatan warning aktif.",
            parse_mode="HTML",
        )
        return

    lines = [
        f"<b>{settings.circle_name} • WARNING RECORD</b>\n"
        f"Target: <code>{target['member_code']}</code> ({len(rows)}/{settings.max_warnings})\n"
    ]
    for r in rows:
        ts = r["created_at"].strftime("%d/%m")
        lines.append(f"• <b>#{r['id']}</b> [{ts}] {html.escape(r['reason'])}")

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


@require_role("Moderator")
async def unwarn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    target = await resolve_target_member(update, context.args)
    if not target:
        await update.message.reply_text(
            f"Format: <code>/unwarn [@user atau {settings.member_id_prefix}-0002]</code>",
            parse_mode="HTML",
        )
        return

    async with db.POOL.acquire() as conn:
        last_warn_id = await conn.fetchval(
            """
            SELECT id FROM warnings
            WHERE user_id = $1 AND active = TRUE
            ORDER BY created_at DESC LIMIT 1
            """,
            target["id"],
        )
        if not last_warn_id:
            await update.message.reply_text("Target tidak memiliki warning aktif.")
            return
        await conn.execute("UPDATE warnings SET active = FALSE WHERE id = $1", last_warn_id)

    await log_moderation_action(
        context,
        update.effective_user,
        "WARNING_REMOVED",
        target_tg_id=target["telegram_id"],
        details=f"{target['member_code']} (Warn #{last_warn_id} dicabut)",
    )
    await update.message.reply_text(
        f"1 poin warning terbaru (<code>#{last_warn_id}</code>) milik <code>{target['member_code']}</code> telah dicabut.",
        parse_mode="HTML",
    )


@require_role("Moderator")
async def mute_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    actor = update.effective_user
    actor_member = context.user_data["member"]
    target = await resolve_target_member(update, context.args)
    if not target:
        await update.message.reply_text(
            f"Format: <code>/mute [@user/{settings.member_id_prefix}-0002] [durasi: 30m/2h/1d] [alasan]</code>",
            parse_mode="HTML",
        )
        return

    if not _can_moderate(actor.id, actor_member["hierarchy_level"], target):
        await update.message.reply_text("Tidak dapat me-mute jabatan yang setara atau lebih tinggi.")
        return

    rem_args = context.args if update.message.reply_to_message else context.args[1:]
    minutes, consumed = _parse_duration_minutes(rem_args[0] if rem_args else None, settings.default_mute_minutes)
    reason = " ".join(rem_args[1:] if consumed else rem_args).strip() or "Pembatasan komunikasi sementara."
    until = datetime.now(timezone.utc) + timedelta(minutes=minutes)

    try:
        await context.bot.restrict_chat_member(
            chat_id=settings.main_group_id,
            user_id=target["telegram_id"],
            permissions=ChatPermissions(can_send_messages=False),
            until_date=until,
        )
    except Exception as exc:
        await update.message.reply_text(f"Gagal membatasi user di grup: {html.escape(str(exc))}", parse_mode="HTML")
        return

    async with db.POOL.acquire() as conn:
        await conn.execute(
            "UPDATE memberships SET status = 'Restricted', updated_by = $1, updated_at = NOW() WHERE user_id = $2",
            actor.id,
            target["id"],
        )

    await log_moderation_action(
        context,
        actor,
        "MEMBER_MUTED",
        target_tg_id=target["telegram_id"],
        details=f"{target['member_code']} ({minutes}m) | {reason}",
    )
    await update.message.reply_text(
        f"<b>{settings.circle_name} • MEMBER MUTED</b>\n\n"
        f"• Target: <code>{target['member_code']}</code> (<b>{html.escape(target['display_name'])}</b>)\n"
        f"• Durasi: <b>{minutes} menit</b>\n"
        f"• Alasan: {html.escape(reason)}",
        parse_mode="HTML",
    )


@require_role("Moderator")
async def unmute_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    target = await resolve_target_member(update, context.args)
    if not target:
        await update.message.reply_text("Format: <code>/unmute [@user atau Member ID]</code>", parse_mode="HTML")
        return

    try:
        await context.bot.restrict_chat_member(
            chat_id=settings.main_group_id,
            user_id=target["telegram_id"],
            permissions=ChatPermissions(
                can_send_messages=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            ),
        )
    except Exception:
        pass

    async with db.POOL.acquire() as conn:
        await conn.execute(
            "UPDATE memberships SET status = 'Active', updated_by = $1, updated_at = NOW() WHERE user_id = $2",
            update.effective_user.id,
            target["id"],
        )

    await log_moderation_action(
        context,
        update.effective_user,
        "MEMBER_UNMUTED",
        target_tg_id=target["telegram_id"],
        details=target["member_code"],
    )
    await update.message.reply_text(
        f"Akses komunikasi <code>{target['member_code']}</code> telah dipulihkan.",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def kick_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    actor = update.effective_user
    actor_member = context.user_data["member"]
    target = await resolve_target_member(update, context.args)
    if not target or not _can_moderate(actor.id, actor_member["hierarchy_level"], target):
        await update.message.reply_text("Target tidak valid atau memiliki jabatan lebih tinggi.")
        return

    reason_args = context.args if update.message.reply_to_message else context.args[1:]
    reason = " ".join(reason_args).strip() or "Dikeluarkan dari grup oleh Administrator."

    try:
        await context.bot.ban_chat_member(chat_id=settings.main_group_id, user_id=target["telegram_id"])
        await context.bot.unban_chat_member(chat_id=settings.main_group_id, user_id=target["telegram_id"])
    except Exception as exc:
        await update.message.reply_text(f"Gagal kick member: {html.escape(str(exc))}", parse_mode="HTML")
        return

    async with db.POOL.acquire() as conn:
        await conn.execute(
            "UPDATE memberships SET status = 'Inactive', updated_by = $1, updated_at = NOW() WHERE user_id = $2",
            actor.id,
            target["id"],
        )

    await log_moderation_action(
        context,
        actor,
        "MEMBER_KICKED",
        target_tg_id=target["telegram_id"],
        details=f"{target['member_code']} | {reason}",
    )
    await update.message.reply_text(
        f"<code>{target['member_code']}</code> dikeluarkan dari grup.\nAlasan: {html.escape(reason)}",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def ban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    actor = update.effective_user
    actor_member = context.user_data["member"]
    target = await resolve_target_member(update, context.args)
    if not target or not _can_moderate(actor.id, actor_member["hierarchy_level"], target):
        await update.message.reply_text("Target tidak valid atau memiliki jabatan lebih tinggi.")
        return

    reason_args = context.args if update.message.reply_to_message else context.args[1:]
    reason = " ".join(reason_args).strip() or "Pelanggaran berat (Permanent Ban)."

    try:
        await context.bot.ban_chat_member(chat_id=settings.main_group_id, user_id=target["telegram_id"])
    except Exception as exc:
        await update.message.reply_text(f"Gagal ban member: {html.escape(str(exc))}", parse_mode="HTML")
        return

    async with db.POOL.acquire() as conn:
        await conn.execute(
            "UPDATE memberships SET status = 'Banned', updated_by = $1, updated_at = NOW() WHERE user_id = $2",
            actor.id,
            target["id"],
        )

    await log_moderation_action(
        context,
        actor,
        "MEMBER_BANNED",
        target_tg_id=target["telegram_id"],
        details=f"{target['member_code']} | {reason}",
    )
    await update.message.reply_text(
        f"<b>{settings.circle_name} • PERMANENT BAN</b>\n\n"
        f"• Target: <code>{target['member_code']}</code>\n"
        f"• Alasan: {html.escape(reason)}",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def unban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    target = await resolve_target_member(update, context.args)
    if not target:
        await update.message.reply_text("Format: <code>/unban [@user atau Member ID]</code>", parse_mode="HTML")
        return

    try:
        await context.bot.unban_chat_member(
            chat_id=settings.main_group_id,
            user_id=target["telegram_id"],
            only_if_banned=True,
        )
    except Exception:
        pass

    async with db.POOL.acquire() as conn:
        await conn.execute(
            "UPDATE memberships SET status = 'Active', updated_by = $1, updated_at = NOW() WHERE user_id = $2",
            update.effective_user.id,
            target["id"],
        )

    await log_moderation_action(
        context,
        update.effective_user,
        "MEMBER_UNBANNED",
        target_tg_id=target["telegram_id"],
        details=target["member_code"],
    )
    await update.message.reply_text(
        f"Status ban <code>{target['member_code']}</code> telah dicabut.",
        parse_mode="HTML",
    )


@require_role("Moderator")
async def purge_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Format: <code>/purge [jumlah 1-50]</code>", parse_mode="HTML")
        return

    count = min(50, max(1, int(context.args[0])))
    chat_id = update.effective_chat.id
    current_msg_id = update.message.message_id
    deleted = 0

    for msg_id in range(current_msg_id, current_msg_id - count - 1, -1):
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
            deleted += 1
        except Exception:
            continue

    notice = await context.bot.send_message(
        chat_id=chat_id,
        text=f"<b>{settings.circle_name}:</b> {deleted} pesan dibersihkan.",
        parse_mode="HTML",
    )
    try:
        if context.job_queue:
            context.job_queue.run_once(
                lambda ctx: ctx.bot.delete_message(chat_id=chat_id, message_id=notice.message_id),
                when=5,
            )
    except Exception:
        pass


@require_role("Moderator")
async def pin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat or not update.message.reply_to_message:
        if update.message:
            await update.message.reply_text("Balas pesan yang ingin di-pin dengan <code>/pin</code>.", parse_mode="HTML")
        return

    await context.bot.pin_chat_message(
        chat_id=update.effective_chat.id,
        message_id=update.message.reply_to_message.message_id,
        disable_notification=False,
    )
    await update.message.reply_text("Pesan berhasil disematkan.")


@require_role("Administrator")
async def lock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return

    await context.bot.set_chat_permissions(
        chat_id=update.effective_chat.id,
        permissions=ChatPermissions(can_send_messages=False),
    )
    await update.message.reply_text(
        f"<b>{settings.circle_name} • CHAT LOCKED</b>\nGrup dikunci sementara oleh Administrator.",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def unlock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return

    await context.bot.set_chat_permissions(
        chat_id=update.effective_chat.id,
        permissions=ChatPermissions(
            can_send_messages=True,
            can_send_polls=True,
            can_send_other_messages=True,
            can_add_web_page_previews=True,
        ),
    )
    await update.message.reply_text(
        f"<b>{settings.circle_name} • CHAT UNLOCKED</b>\nAkses percakapan grup dibuka kembali.",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def slowmode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Format: <code>/slowmode [detik: 0/10/30/60]</code>", parse_mode="HTML")
        return

    delay = int(context.args[0])
    await context.bot.set_chat_slow_mode_delay(chat_id=update.effective_chat.id, slow_mode_delay=delay)
    await update.message.reply_text(f"Slowmode diatur ke <b>{delay} detik</b>.", parse_mode="HTML")


@require_member
async def report_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    if not update.message.reply_to_message or not update.message.reply_to_message.from_user:
        await update.message.reply_text("Balas pesan anggota yang bermasalah dengan <code>/report [alasan]</code>.", parse_mode="HTML")
        return

    reported_user = update.message.reply_to_message.from_user
    reason = " ".join(context.args).strip() or "Laporan pelanggaran oleh anggota."

    async with db.POOL.acquire() as conn:
        rep_id = await conn.fetchval(
            """
            INSERT INTO reports (reporter_id, reported_id, reason)
            VALUES ($1, $2, $3)
            RETURNING id
            """,
            update.effective_user.id,
            reported_user.id,
            reason,
        )

    await update.message.reply_text(
        f"Laporan <b>#{rep_id}</b> tercatat dan diteruskan ke jajaran Staff.",
        parse_mode="HTML",
    )
    try:
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>{settings.circle_name} • INCOMING REPORT #{rep_id}</b>\n\n"
                f"• Pelapor: {update.effective_user.mention_html()} (<code>{update.effective_user.id}</code>)\n"
                f"• Terlapor: {reported_user.mention_html()} (<code>{reported_user.id}</code>)\n"
                f"• Alasan: {html.escape(reason)}\n\n"
                "<i>Tindak lanjuti langsung lewat tombol di /dashboard.</i>"
            ),
            parse_mode="HTML",
        )
    except Exception:
        pass


@require_role("Moderator")
async def logs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT action, actor_telegram_id, details, created_at
            FROM moderation_logs
            ORDER BY created_at DESC
            LIMIT 12
            """
        )

    if not rows:
        await update.message.reply_text("Belum ada log aktivitas tercatat.")
        return

    lines = [f"<b>{settings.circle_name} • RECENT AUDIT LOGS</b>\n"]
    for r in rows:
        ts = r["created_at"].strftime("%d/%m %H:%M")
        lines.append(f"• [{ts}] <b>{r['action']}</b> — {html.escape((r['details'] or '-')[:65])}")

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")
