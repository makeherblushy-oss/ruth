import html
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.utils.permissions import (
    get_member_record,
    is_owner,
    log_moderation_action,
    require_role,
    resolve_target_member,
)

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
    default_val = DYNAMIC_CONFIG_DEFAULTS.get(key, "")
    val = await conn.fetchval("SELECT value FROM bot_settings WHERE key = $1", key)
    return val if val is not None else default_val


async def set_dynamic_setting(conn, key: str, value: str) -> None:
    await conn.execute(
        """
        INSERT INTO bot_settings (key, value, updated_at)
        VALUES ($1, $2, NOW())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
        """,
        key,
        value,
    )


def build_main_dashboard_keyboard() -> InlineKeyboardMarkup:
    keyboard = [
        [
            InlineKeyboardButton("👥 Member & Fix Typo", callback_data="dash:members"),
            InlineKeyboardButton("👑 Staff & Tambah Admin", callback_data="dash:staff"),
        ],
        [
            InlineKeyboardButton("🛡 Moderasi & Report", callback_data="dash:mod_center"),
            InlineKeyboardButton("🚫 Filter Kata Terlarang", callback_data="dash:filter_center"),
        ],
        [
            InlineKeyboardButton("⚠️ Daftar Warning", callback_data="dash:warnings"),
            InlineKeyboardButton("📅 Manajemen Event", callback_data="dash:events"),
        ],
        [
            InlineKeyboardButton("📢 Pengumuman & DM", callback_data="dash:announcements"),
            InlineKeyboardButton("📊 Statistik Circle", callback_data="dash:analytics"),
        ],
        [
            InlineKeyboardButton("⚙️ Otomasi & Pengaturan", callback_data="dash:config"),
            InlineKeyboardButton("📜 Log Aktivitas", callback_data="dash:logs"),
        ],
        [
            InlineKeyboardButton("📚 Kamus & Panduan Admin", callback_data="dash:dictionary"),
            InlineKeyboardButton("🏠 Menu Member", callback_data="mem:home"),
        ],
        [
            InlineKeyboardButton("✖ Tutup Panel", callback_data="dash:close"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def back_keyboard(extra_buttons: list[list[InlineKeyboardButton]] | None = None) -> InlineKeyboardMarkup:
    rows = extra_buttons[:] if extra_buttons else []
    rows.append([InlineKeyboardButton("« Kembali ke Panel Admin", callback_data="dash:home")])
    return InlineKeyboardMarkup(rows)


async def is_authorized_staff(tg_user_id: int) -> bool:
    if is_owner(tg_user_id):
        return True
    record = await get_member_record(tg_user_id)
    if not record:
        return False
    return (record["hierarchy_level"] or 6) <= 5


@require_role("Moderator")
async def dashboard_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    member = context.user_data["member"]
    scope = "Private Chat (PC)" if update.effective_chat and update.effective_chat.type == "private" else "Group"
    text = (
        f"<b>{settings.circle_name} • CONTROL PANEL</b>\n\n"
        f"• Operator: <code>{member['member_code']}</code> ({html.escape(member['role_name'])})\n"
        f"• Mode: <b>{scope}</b>\n\n"
        "Pilih menu pengelolaan di bawah ini:"
    )
    await update.message.reply_text(
        text,
        reply_markup=build_main_dashboard_keyboard(),
        parse_mode="HTML",
    )


async def dashboard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from bot.handlers.dashboard_sections import dispatch_dashboard_section

    query = update.callback_query
    if not query or not query.from_user or not query.data:
        return

    if not await is_authorized_staff(query.from_user.id):
        await query.answer("Akses ditolak: Khusus jajaran Staff.", show_alert=True)
        return

    action = query.data
    if action == "dash:close":
        context.user_data.pop("admin_awaiting", None)
        await query.answer("Panel ditutup.")
        await query.delete_message()
        return

    if action == "dash:cancel_input":
        context.user_data.pop("admin_awaiting", None)
        await query.answer("Input dibatalkan.")
        action = "dash:home"

    if action == "dash:home":
        await query.answer()
        record = await get_member_record(query.from_user.id)
        code = record["member_code"] if record else f"{settings.member_id_prefix}-0001"
        role = record["role_name"] if record else ("Co-Founder" if is_owner(query.from_user.id) else "Moderator")
        text = (
            f"<b>{settings.circle_name} • CONTROL PANEL</b>\n\n"
            f"• Operator: <code>{code}</code> ({html.escape(role)})\n\n"
            "Pilih menu pengelolaan di bawah ini:"
        )
        if query.message and query.message.photo:
            await query.message.reply_text(text, reply_markup=build_main_dashboard_keyboard(), parse_mode="HTML")
        else:
            await query.edit_message_text(text, reply_markup=build_main_dashboard_keyboard(), parse_mode="HTML")
        return

    if db.POOL is None:
        await query.answer("Database tidak terhubung.", show_alert=True)
        return

    async with db.POOL.acquire() as conn:
        await dispatch_dashboard_section(query, context, conn, action)


async def handle_admin_interactive_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Menangkap input teks admin saat memperbaiki typo nama/bio anggota lewat tombol."""
    if not update.message or not update.effective_user or not update.message.text:
        return
    if db.POOL is None:
        return

    mode = context.user_data.get("admin_awaiting")
    if mode not in ("fix_name", "fix_bio"):
        return

    if not await is_authorized_staff(update.effective_user.id):
        context.user_data.pop("admin_awaiting", None)
        return

    raw = update.message.text.strip()
    if "|" not in raw:
        await update.message.reply_text(
            f"Format wajib memakai pemisah <code>|</code>.\n"
            f"Contoh: <code>{settings.member_id_prefix}-0002 | Teks Baru</code>",
            parse_mode="HTML",
        )
        return

    target_token, new_value = [p.strip() for p in raw.split("|", 1)]
    target = await resolve_target_member(update, [target_token])
    if not target:
        await update.message.reply_text(
            f"Anggota <code>{html.escape(target_token)}</code> tidak ditemukan. "
            "Kirim ulang dengan Member ID atau @username yang valid:",
            parse_mode="HTML",
        )
        return

    if mode == "fix_name":
        if not new_value or len(new_value) > 64:
            await update.message.reply_text("Nama baru harus 1–64 karakter. Kirim ulang:")
            return
        async with db.POOL.acquire() as conn:
            await conn.execute("UPDATE users SET display_name = $1 WHERE id = $2", new_value, target["id"])
        field_label = "Display Name"
    else:
        if not new_value or len(new_value) > 250:
            await update.message.reply_text("Bio baru harus 1–250 karakter. Kirim ulang:")
            return
        async with db.POOL.acquire() as conn:
            await conn.execute("UPDATE users SET bio = $1 WHERE id = $2", new_value, target["id"])
        field_label = "Bio"

    context.user_data.pop("admin_awaiting", None)
    await log_moderation_action(
        context,
        update.effective_user,
        "ADMIN_FIX_PROFILE_TYPO",
        target_tg_id=target["telegram_id"],
        details=f"{target['member_code']} ({field_label}) -> {new_value[:80]}",
    )
    await update.message.reply_text(
        f"<b>✅ PROFIL ANGGOTA DIPERBAIKI</b>\n\n"
        f"• Member ID: <code>{target['member_code']}</code>\n"
        f"• Bagian Diubah: <b>{field_label}</b>\n"
        f"• Nilai Baru: <b>{html.escape(new_value)}</b>",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("« Kembali ke Panel Admin", callback_data="dash:home")]]
        ),
        parse_mode="HTML",
    )
