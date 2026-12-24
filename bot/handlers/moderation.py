import html
from datetime import datetime, timedelta, timezone
from telegram import ChatPermissions, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.moderation_service import can_target,change_restriction,target_chat,can_manage_mute
from bot.utils.permissions import (
    get_member_record, is_owner,
    log_moderation_action,
    require_member,
    require_role,
    resolve_target_member,
)


def _can_moderate(actor_tg_id: int, actor_level: int, target_record) -> bool:
    if is_owner(actor_tg_id):
        return not is_owner(target_record["telegram_id"]) and (target_record["hierarchy_level"] or 6)>2
    if is_owner(target_record["telegram_id"]):
        return False
    target_level = target_record["hierarchy_level"] or 6
    return (actor_level or 6) < target_level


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
    if update.effective_chat.type != "private":
        await update.message.reply_text("Catatan warning tersedia di PM Ruthless.")
        return
    actor=context.user_data["member"]
    target=await resolve_target_member(update, context.args) if context.args else actor
    if not target:
        await update.message.reply_text("Anggota tidak ditemukan.")
        return
    level=actor.get("hierarchy_level") or 6
    if target["telegram_id"]!=update.effective_user.id and not (is_owner(update.effective_user.id) or level<=5):
        await update.message.reply_text("Kamu hanya dapat melihat catatan warning milikmu sendiri.")
        return
    async with db.POOL.acquire() as conn:
        rows=await conn.fetch("""SELECT id,reason,created_at FROM warnings
            WHERE user_id=$1 AND active=TRUE ORDER BY created_at DESC,id DESC LIMIT 15""",target["id"])
        total=await conn.fetchval("SELECT COUNT(*) FROM warnings WHERE user_id=$1 AND active=TRUE",target["id"])
    if not rows:
        await update.message.reply_text("Tidak ada catatan warning aktif.")
        return
    # Use plain text rather than truncating escaped entities.
    await update.message.reply_text("\n".join([f"Warning aktif · {target['member_code']} ({total}/{settings.max_warnings})"]+
        [f"• #{r['id']} · {r['created_at'].strftime('%d/%m')} · {(r['reason'] or '-')[:150]}" for r in rows]))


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

    if not can_target(update.effective_user,context.user_data.get("member"),target):
        await update.message.reply_text("Akses ditolak untuk target ini.")
        return

    async with db.POOL.acquire() as conn:
        last_warn_id=await conn.fetchval("""UPDATE warnings SET active=FALSE
            WHERE id=(SELECT id FROM warnings WHERE user_id=$1 AND active=TRUE
                ORDER BY created_at DESC,id DESC LIMIT 1 FOR UPDATE)
            AND active=TRUE RETURNING id""",target["id"])
        if not last_warn_id:
            await update.message.reply_text("Target tidak memiliki warning aktif.")
            return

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


async def _sanction_command(update,context,action):
    if not update.message or not update.effective_user or db.POOL is None:
        return
    actor=update.effective_user
    target=await resolve_target_member(update,context.args)
    if not target:
        await update.message.reply_text(f"Pilih anggota dengan reply pesan atau /{action} @username / Member ID.")
        return
    required=4 if action in ("ban","unban","kick") else 5
    actor_record=context.user_data.get("member")
    if action in ("mute","unmute"):
        if not await can_manage_mute(context.bot,actor.id):
            await update.message.reply_text("Mute dan unmute khusus operator bot dan pemilik grup.")
            return
        if actor.id!=settings.owner_id:actor_record={**(actor_record or {}),"hierarchy_level":1}
    if not can_target(actor,actor_record,target,min_level=required):
        await update.message.reply_text("Akses ditolak untuk target ini.")
        return
    tail=context.args if update.message.reply_to_message else context.args[1:]
    minutes=settings.default_mute_minutes
    if action=="mute":
        minutes,used=_parse_duration_minutes(tail[0] if tail else None,minutes)
        tail=tail[1:] if used else tail
    reason=" ".join(tail).strip() or "Moderasi staff"
    out=await change_restriction(context.bot,target_chat(update),target["telegram_id"],action,
        actor_id=actor.id,minutes=minutes,reason=reason)
    await update.message.reply_text(f"{target['member_code']} · {out.message}")
    if out.ok:
        await log_moderation_action(context,actor,f"MEMBER_{action.upper()}",target["telegram_id"],reason)


@require_member
async def mute_cmd(update,context):
    await _sanction_command(update,context,"mute")

@require_member
async def unmute_cmd(update,context):
    await _sanction_command(update,context,"unmute")

@require_role("Administrator")
async def kick_cmd(update,context):
    await _sanction_command(update,context,"kick")

@require_role("Administrator")
async def ban_cmd(update,context):
    await _sanction_command(update,context,"ban")

@require_role("Administrator")
async def unban_cmd(update,context):
    await _sanction_command(update,context,"unban")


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

    for msg_id in range(current_msg_id - 1, max(0,current_msg_id - count - 1), -1):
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
async def lock_cmd(update,context):
    if not update.message or update.effective_chat.type not in ("group","supergroup"):return
    import json
    chat_id=update.effective_chat.id
    key=f"lock:{chat_id}"
    async with db.POOL.acquire() as conn:
        existing=await conn.fetchval("SELECT value FROM bot_settings WHERE key=$1",key)
        if existing:
            await update.message.reply_text("Grup sudah dalam mode lock Ruthless.");return
        chat=await context.bot.get_chat(chat_id)
        if not chat.permissions:
            await update.message.reply_text("Izin grup tidak dapat diperiksa.");return
        await conn.execute("INSERT INTO bot_settings(key,value) VALUES($1,$2)",key,json.dumps(chat.permissions.to_dict()))
    try:
        await context.bot.set_chat_permissions(chat_id,ChatPermissions.no_permissions(),use_independent_chat_permissions=True)
    except Exception:
        await update.message.reply_text("Lock belum berhasil. Snapshot izin tersimpan; gunakan /unlock untuk pemulihan.");return
    await update.message.reply_text("Grup dikunci. /unlock mengembalikan izin sebelumnya.")

@require_role("Administrator")
async def unlock_cmd(update,context):
    if not update.message or update.effective_chat.type not in ("group","supergroup"):return
    import json
    chat_id=update.effective_chat.id;key=f"lock:{chat_id}"
    async with db.POOL.acquire() as conn:snapshot=await conn.fetchval("SELECT value FROM bot_settings WHERE key=$1",key)
    if not snapshot:
        await update.message.reply_text("Tidak ada snapshot lock. Atur izin default melalui Pengaturan Grup Telegram.");return
    try:
        perms=ChatPermissions.de_json(json.loads(snapshot),context.bot)
        await context.bot.set_chat_permissions(chat_id,perms,use_independent_chat_permissions=True)
    except Exception:
        await update.message.reply_text("Unlock belum berhasil, snapshot tetap aman.");return
    async with db.POOL.acquire() as conn:await conn.execute("DELETE FROM bot_settings WHERE key=$1",key)
    await update.message.reply_text("Izin grup sebelumnya dipulihkan.")


@require_role("Administrator")
async def slowmode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Format: <code>/slowmode [detik: 0/10/30/60]</code>", parse_mode="HTML")
        return

    delay = int(context.args[0])
    await update.message.reply_text("Slowmode diatur lewat Info grup → Edit → Permissions di Telegram; Bot API tidak menyediakan tombol ini.")


@require_member
async def report_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return
    if update.effective_chat.type != "private":
        await update.message.reply_text("Laporan bersifat privat. Buka PM Ruthless → Bantuan, lalu /report [Member ID] [alasan]. Jangan tulis detail di grup.")
        return
    if len(context.args)<2:
        await update.message.reply_text("Format: /report RTH-0002 alasan (atau pakai @username/Telegram ID). Identitas hanya untuk staff.")
        return
    target=await resolve_target_member(update,context.args)
    if not target or target["telegram_id"]==update.effective_user.id:
        await update.message.reply_text("Target laporan belum valid.")
        return
    reason=" ".join(context.args[1:]).strip()
    if not reason or len(reason)>600:
        await update.message.reply_text("Tulis alasan laporan 1–600 karakter.")
        return
    async with db.POOL.acquire() as conn:
        rep_id=await conn.fetchval("""INSERT INTO reports (reporter_id,reported_id,reason,chat_id)
            VALUES($1,$2,$3,$4) RETURNING id""",update.effective_user.id,target["telegram_id"],reason,settings.main_group_id)
    await update.message.reply_text(f"Laporan #{rep_id} tercatat. Staff akan meninjaunya di panel.")
    try:
        await context.bot.send_message(chat_id=settings.log_group_id,
            text=f"Laporan #{rep_id} menunggu review. Buka /dashboard di PM.")
    except Exception:
        pass


@require_role("Moderator")
async def logs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return
    if update.effective_chat.type != "private":
        await update.message.reply_text("Log staff hanya tersedia di PM.")
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT action, actor_id, details, created_at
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
