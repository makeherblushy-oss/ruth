import html
import logging
from telegram import Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.lifecycle import ensure_registered,registration_block_reason,registration_message,refresh_member_access,verification_retry_keyboard
from bot.handlers.member_callbacks import fetch_ic_photo_bytes, member_home_keyboard, home_text
from bot.utils.card_generator import generate_member_card
from bot.utils.permissions import (
    get_member_record,
    is_owner,
    require_member,
    resolve_target_member,
)


async def _reply_registration_reason(update,user,reason):
    keyboard=None
    if reason=="pending_verification":
        try:keyboard=await verification_retry_keyboard(user.id)
        except Exception:pass
    await update.message.reply_text(registration_message(reason),reply_markup=keyboard)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    user = update.effective_user
    if update.effective_chat.type != "private":
        me = await context.bot.get_me()
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        await update.message.reply_text("Buka menu Ruthless di chat pribadi.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Buka Ruthless",url=f"https://t.me/{me.username}?start=hub")]]))
        return
    raw_rec = await get_member_record(user.id)
    if raw_rec:
        raw_rec,reason,_=await refresh_member_access(context.bot,user,raw_rec)
        if reason:
            if reason=="pending_verification":
                await _reply_registration_reason(update,user,reason);return
            rec={**raw_rec,"status":"Restricted"}
            sent=await update.message.reply_text(registration_message(reason)+"\n\n"+home_text(rec),
                reply_markup=member_home_keyboard(rec),parse_mode="HTML")
            context.user_data.update(ui_panel_msg_id=sent.message_id,ui_panel_chat_id=sent.chat_id)
            return
    if not raw_rec:
        actual=None;reason=None
        try:
            if not is_owner(user.id):
                actual=await context.bot.get_chat_member(settings.main_group_id,user.id)
                reason=await registration_block_reason(actual,user.id)
        except Exception:
            reason="unavailable"
        if reason:
            await _reply_registration_reason(update,user,reason);return
        try:
            await ensure_registered(user,activate=True,telegram_status=actual.status if actual else None)
            raw_rec=await get_member_record(user.id)
        except Exception as exc:
            logging.getLogger(__name__).error("Registration rejected: %s table=%s column=%s",type(exc).__name__,getattr(exc,"table_name",None),getattr(exc,"column_name",None))
        if not raw_rec:
            await update.message.reply_text(registration_message("storage"));return

    rec = dict(raw_rec)
    if rec.get("status") == "Banned" and not is_owner(user.id):
        await update.message.reply_text("Akun dibatasi. Hubungi staff untuk review.")
        return
    if getattr(context,"args",None) and context.args[0]=="christmas":
        from bot.handlers import christmas
        await christmas.cmd(update,context);return
    if getattr(context,"args",None) and context.args[0] in ("unsent","unsent_christmas"):
        from bot.handlers.menfess import cmd
        await cmd(update,context,christmas=context.args[0]=="unsent_christmas");return
    context.user_data.pop("mem_awaiting",None)
    context.user_data.pop("admin_awaiting",None)
    if context.user_data.get("unsent_draft"):context.user_data["unsent_draft"].pop("input",None)
    sent = await update.message.reply_text(home_text(rec),reply_markup=member_home_keyboard(rec),parse_mode="HTML")
    context.user_data["ui_panel_msg_id"] = sent.message_id
    context.user_data["ui_panel_chat_id"] = sent.chat_id


async def help_cmd(update,context):
    if not update.message:return
    me=await context.bot.get_me()
    from telegram import InlineKeyboardButton,InlineKeyboardMarkup
    await update.message.reply_text("Buka /start untuk Member Hub, /card untuk Member Pass, atau /menfess untuk Unsent. Staff dapat memakai /dashboard. Moderasi cepat: reply pesan target dengan /warn, /mute atau /unmute sesuai hak.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Buka menu",url=f"https://t.me/{me.username}?start=hub")]]))


async def register_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return
    user=update.effective_user
    existing=await get_member_record(user.id)
    if existing:
        existing,reason,_=await refresh_member_access(context.bot,user,existing)
        if reason:
            await _reply_registration_reason(update,user,reason);return
        await update.message.reply_text(f"Member ID kamu: {existing['member_code']}. Buka /start untuk menu.")
        return
    actual=None
    if not is_owner(user.id):
        try:
            actual=await context.bot.get_chat_member(settings.main_group_id,user.id)
            reason=await registration_block_reason(actual,user.id)
        except Exception:
            reason="unavailable"
        if reason:
            await _reply_registration_reason(update,user,reason);return
    try:
        code,_=await ensure_registered(user,activate=True,telegram_status=actual.status if actual else None)
    except Exception as exc:
        logging.getLogger(__name__).error("Registration rejected: %s table=%s column=%s",type(exc).__name__,getattr(exc,"table_name",None),getattr(exc,"column_name",None))
        await update.message.reply_text(registration_message("storage"));return
    await update.message.reply_text(f"Terdaftar · {code}. Buka /start untuk menu.")


@require_member
async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    target = await resolve_target_member(update, context.args) if context.args or update.message.reply_to_message else context.user_data["member"]
    if not target:
        await update.message.reply_text("Anggota tidak ditemukan.")
        return

    rec = dict(target)
    async with db.POOL.acquire() as conn:
        warn_cnt = await conn.fetchval(
            "SELECT COUNT(*) FROM warnings WHERE user_id = $1 AND active = TRUE",
            rec["id"],
        )
        char_name = await conn.fetchval(
            "SELECT char_name FROM characters WHERE user_id = $1",
            rec["id"],
        )
        face_name = await conn.fetchval(
            "SELECT face_name FROM faceclaims WHERE user_id = $1",
            rec["id"],
        )

    status_val = rec.get("membership_status") or rec.get("status") or "Active"
    msg_cnt = rec.get("message_count") or 0

    await update.message.reply_text(
        f"<b>{settings.circle_name} • PROFIL ANGGOTA</b>\n\n"
        f"• Member ID: <code>{rec.get('member_code')}</code>\n"
        f"• Nama: <b>{html.escape(rec.get('display_name') or 'Member')}</b>\n"
        f"• Jabatan: <b>{html.escape(rec.get('role_name') or 'Member')}</b>\n"
        f"• Status: <b>{html.escape(status_val)}</b>\n"
        f"• Total Pesan: <b>{msg_cnt:,}</b>\n"
        f"• Warning Aktif: <b>{warn_cnt}/{settings.max_warnings}</b>\n"
        f"• Karakter RP: <b>{html.escape(char_name or '-')}</b>\n"
        f"• Face Claim: <b>{html.escape(face_name or '-')}</b>\n"
        f"• Bio: <i>{html.escape(rec.get('bio') or '-')}</i>",
        parse_mode="HTML",
    )


@require_member
async def card_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    if update.effective_chat.type!="private":
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        me=await context.bot.get_me()
        await update.message.reply_text("Member Pass tersedia di PM. Kamu bisa membagikan kartunya sendiri.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Buka bot",url=f"https://t.me/{me.username}")]]))
        return

    rec = dict(context.user_data["member"])
    async with db.POOL.acquire() as conn:
        char_name = await conn.fetchval(
            "SELECT char_name FROM characters WHERE user_id = $1",
            rec["id"],
        )

    rec["char_name"] = char_name
    avatar_bytes = await fetch_ic_photo_bytes(context, rec["telegram_id"])
    card_buf = generate_member_card(member=rec, avatar_bytes=avatar_bytes)

    await update.message.reply_photo(
        photo=card_buf,
        caption=(
            f"<b>{settings.circle_name} • MEMBER PASS</b>\n"
            f"ID: <code>{rec.get('member_code')}</code> • <b>{html.escape(rec.get('display_name') or 'Member')}</b>"
        ),
        parse_mode="HTML",
    )


@require_member
async def member_list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        total = await conn.fetchval("SELECT COUNT(*) FROM memberships WHERE status='Active'")
        rows = await conn.fetch(
            """
            SELECT u.member_code, u.display_name, r.name AS role_name
            FROM users u
            JOIN roles r ON u.role_id = r.id
            JOIN memberships m ON m.user_id=u.id
            WHERE m.status='Active'
            ORDER BY u.id ASC
            LIMIT 25
            """
        )

    lines = [
        f"{i:02d} · <b>{html.escape(r['display_name'])}</b> · <code>{html.escape(r['member_code'] or '—')}</code> ({html.escape(r['role_name'])})"
        for i,r in enumerate(rows,1)
    ] or ["• Belum ada anggota terdaftar."]

    await update.message.reply_text(
        f"<b>{settings.circle_name} • ANGGOTA AKTIF ({total})</b>\n\n" + "\n".join(lines)
        + ("\n\nLanjutkan di Member Hub → Anggota." if total>25 else ""),
        parse_mode="HTML",
    )


@require_member
async def whois_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    target = await resolve_target_member(update, context.args)
    if not target:
        await update.message.reply_text(
            f"Format: <code>/whois [@username/ID/{settings.member_id_prefix}-0001]</code> atau reply pesan anggota.",
            parse_mode="HTML",
        )
        return

    rec = dict(target)
    status_val = rec.get("membership_status") or rec.get("status") or "Active"
    await update.message.reply_text(
        f"<b>{settings.circle_name} • WHOIS LOOKUP</b>\n\n"
        f"• Member ID: <code>{rec.get('member_code')}</code>\n"
        f"• Telegram ID: <code>{rec.get('telegram_id')}</code>\n"
        f"• Nama: <b>{html.escape(rec.get('display_name') or 'Member')}</b>\n"
        f"• Jabatan: <b>{html.escape(rec.get('role_name') or 'Member')}</b>\n"
        f"• Status: <b>{html.escape(status_val)}</b>",
        parse_mode="HTML",
    )


@require_member
async def setname_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    new_name = " ".join(context.args).strip()
    if not new_name:
        await update.message.reply_text("Format: <code>/setname [Nama Baru]</code>", parse_mode="HTML")
        return

    if len(new_name) > 64:
        await update.message.reply_text("Nama maksimal 64 karakter.")
        return

    rec = dict(context.user_data["member"])
    async with db.POOL.acquire() as conn:
        await conn.execute("UPDATE users SET display_name = $1 WHERE id = $2", new_name, rec["id"])

    await update.message.reply_text(
        f"Nama tampilan diperbarui menjadi <b>{html.escape(new_name)}</b>.",
        parse_mode="HTML",
    )


@require_member
async def setbio_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    new_bio = " ".join(context.args).strip()
    if not new_bio:
        await update.message.reply_text("Format: <code>/setbio [Bio Singkat]</code>", parse_mode="HTML")
        return

    if len(new_bio) > 250:
        await update.message.reply_text("Bio maksimal 250 karakter.")
        return

    rec = dict(context.user_data["member"])
    async with db.POOL.acquire() as conn:
        await conn.execute("UPDATE users SET bio = $1 WHERE id = $2", new_bio, rec["id"])

    await update.message.reply_text(
        f"Bio profil diperbarui:\n<i>{html.escape(new_bio)}</i>",
        parse_mode="HTML",
    )


async def id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    target_user = (
        update.message.reply_to_message.from_user
        if update.message.reply_to_message and update.message.reply_to_message.from_user
        else update.effective_user
    )
    raw_rec = await get_member_record(target_user.id)
    m_code = dict(raw_rec).get("member_code") if raw_rec else "Belum Terdaftar"
    chat_line = (
        f"• Chat ID: <code>{update.effective_chat.id}</code>\n"
        if update.effective_chat and update.effective_chat.type != "private"
        else ""
    )

    await update.message.reply_text(
        f"<b>{settings.circle_name} • IDENTIFIER</b>\n\n"
        f"• Nama: <b>{html.escape(target_user.full_name)}</b>\n"
        f"• Telegram ID: <code>{target_user.id}</code>\n"
        f"• Member ID: <code>{m_code}</code>\n"
        f"{chat_line}",
        parse_mode="HTML",
    )


@require_member
async def check_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    rec = dict(context.user_data["member"])
    async with db.POOL.acquire() as conn:
        warn_cnt = await conn.fetchval(
            "SELECT COUNT(*) FROM warnings WHERE user_id = $1 AND active = TRUE",
            rec["id"],
        )
        fc = await conn.fetchval("SELECT face_name FROM faceclaims WHERE user_id = $1", rec["id"])

    status_val = rec.get("membership_status") or rec.get("status") or "Active"
    await update.message.reply_text(
        f"<b>{settings.circle_name} • STATUS KEANGGOTAAN</b>\n\n"
        f"• ID: <code>{rec.get('member_code')}</code>\n"
        f"• Status: <b>{html.escape(status_val)}</b>\n"
        f"• Warning: <b>{warn_cnt}/{settings.max_warnings}</b>\n"
        f"• Face Claim: <b>{html.escape(fc or 'Belum diklaim')}</b>",
        parse_mode="HTML",
    )


@require_member
async def leave_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    if not context.args or context.args[0].lower() != "confirm":
        await update.message.reply_text(
            "Jika kamu yakin ingin keluar dan menonaktifkan keanggotaan circle, ketik:\n"
            "<code>/leave confirm</code>",
            parse_mode="HTML",
        )
        return

    rec = dict(context.user_data["member"])
    if is_owner(rec["telegram_id"]):
        await update.message.reply_text("Akun pemilik utama tidak dapat dinonaktifkan.")
        return

    async with db.POOL.acquire() as conn:
        await conn.execute(
            "UPDATE memberships SET status = 'Left', updated_at = NOW() WHERE user_id = $1",
            rec["id"],
        )

    await update.message.reply_text(
        f"Status keanggotaan <code>{rec.get('member_code')}</code> telah diubah menjadi <b>Left</b>.",
        parse_mode="HTML",
    )
