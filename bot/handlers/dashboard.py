import html
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.utils.permissions import get_member_record, is_owner, log_moderation_action, require_role
from bot.utils.ui_helper import edit_tracked_panel, smart_render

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


def build_dashboard_home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("👥 Member & Fix Typo", callback_data="dash:members"),
                InlineKeyboardButton("👑 Staff & Admin", callback_data="dash:staff"),
            ],
            [
                InlineKeyboardButton("🛡 Moderasi & Report", callback_data="dash:mod_center"),
                InlineKeyboardButton("🚫 Filter Kata", callback_data="dash:filter_center"),
            ],
            [
                InlineKeyboardButton("⚠️ Daftar Warning", callback_data="dash:warnings"),
                InlineKeyboardButton("📅 Event & Jadwal", callback_data="dash:events"),
            ],
            [
                InlineKeyboardButton("📢 Pengumuman", callback_data="dash:announcements"),
                InlineKeyboardButton("📊 Statistik", callback_data="dash:analytics"),
            ],
            [
                InlineKeyboardButton("⚙️ Pengaturan & Backup", callback_data="dash:config"),
                InlineKeyboardButton("📜 Log Audit", callback_data="dash:logs"),
            ],
            [
                InlineKeyboardButton("📚 Kamus & Panduan Admin", callback_data="dash:dictionary"),
            ],
        ]
    )


def back_keyboard(extra_rows: list[list[InlineKeyboardButton]] | None = None) -> InlineKeyboardMarkup:
    rows = list(extra_rows) if extra_rows else []
    rows.append([InlineKeyboardButton("⬅ Kembali ke Dashboard", callback_data="dash:home")])
    return InlineKeyboardMarkup(rows)


async def _render_home_text(conn) -> str:
    total_members = await conn.fetchval("SELECT COUNT(*) FROM users")
    active_members = await conn.fetchval("SELECT COUNT(*) FROM memberships WHERE status = 'Active'")
    open_reports = await conn.fetchval("SELECT COUNT(*) FROM reports WHERE status = 'Open'")
    active_warns = await conn.fetchval("SELECT COUNT(*) FROM warnings WHERE active = TRUE")
    filter_state = await get_dynamic_setting(conn, "filter_enabled")
    gate_state = await get_dynamic_setting(conn, "verification_gate")

    return (
        f"<b>{settings.circle_name} • ADMIN CONTROL PANEL</b>\n\n"
        f"• Total Member: <b>{total_members}</b> ({active_members} Active)\n"
        f"• Laporan Terbuka: <b>{open_reports}</b> | Warning Aktif: <b>{active_warns}</b>\n"
        f"• Content Filter: <b>{filter_state.upper()}</b> | Gate: <b>{gate_state.upper()}</b>\n\n"
        "Pilih kategori kendali di bawah ini:"
    )


@require_role("Moderator")
async def dashboard_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    context.user_data.pop("admin_awaiting", None)
    async with db.POOL.acquire() as conn:
        text = await _render_home_text(conn)

    sent = await update.message.reply_text(
        text,
        reply_markup=build_dashboard_home_keyboard(),
        parse_mode="HTML",
    )
    context.user_data["ui_panel_msg_id"] = sent.message_id
    context.user_data["ui_panel_chat_id"] = sent.chat_id


async def dashboard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from bot.handlers.dashboard_sections import dispatch_dashboard_section

    query = update.callback_query
    if not query or not query.from_user or not query.data:
        return

    if db.POOL is None:
        await query.answer("Database belum siap.", show_alert=True)
        return

    actor_id = query.from_user.id
    member = await get_member_record(actor_id)
    if not is_owner(actor_id) and (not member or (member["hierarchy_level"] or 6) > 5):
        await query.answer("Akses ditolak. Khusus jajaran Staff.", show_alert=True)
        return

    action = query.data
    if action != "dash:cancel_input":
        context.user_data.pop("admin_awaiting", None)

    async with db.POOL.acquire() as conn:
        if action in ("dash:home", "dash:cancel_input"):
            context.user_data.pop("admin_awaiting", None)
            await query.answer("Dibatalkan" if action == "dash:cancel_input" else None)
            text = await _render_home_text(conn)
            await smart_render(query, context, text, build_dashboard_home_keyboard())
            return

        await dispatch_dashboard_section(query, context, conn, action)


async def handle_admin_interactive_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Memproses balasan teks admin untuk memperbaiki typo profil di panel yang sama."""
    mode = context.user_data.get("admin_awaiting")
    if mode not in ("fix_name", "fix_bio") or not update.message or not update.effective_user:
        return False

    if db.POOL is None or not update.message.text:
        return False

    raw = update.message.text.strip()
    try:
        await update.message.delete()
    except Exception:
        pass

    if "|" not in raw:
        await edit_tracked_panel(
            context,
            update.message,
            f"<b>⚠️ Format Salah</b>\n\nGunakan tanda pemisah <code>|</code>:\n"
            f"<code>{settings.member_id_prefix}-0002 | Teks Baru</code>",
            InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="dash:cancel_input")]]),
        )
        return True

    target_code, new_val = [p.strip() for p in raw.split("|", 1)]
    if not target_code or not new_val:
        await edit_tracked_panel(
            context,
            update.message,
            "<b>⚠️ Data Kosong</b>\n\nMember ID dan isi baru tidak boleh kosong. Kirim ulang:",
            InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="dash:cancel_input")]]),
        )
        return True

    async with db.POOL.acquire() as conn:
        target = await conn.fetchrow(
            "SELECT id, telegram_id, member_code FROM users WHERE UPPER(member_code) = UPPER($1)",
            target_code,
        )
        if not target:
            await edit_tracked_panel(
                context,
                update.message,
                f"<b>⚠️ ID Tidak Ditemukan</b>\n\nMember ID <code>{html.escape(target_code)}</code> tidak ada. Kirim ulang:",
                InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="dash:cancel_input")]]),
            )
            return True

        if mode == "fix_name":
            await conn.execute("UPDATE users SET display_name = $1 WHERE id = $2", new_val[:64], target["id"])
            field_label = "Display Name"
        else:
            await conn.execute("UPDATE users SET bio = $1 WHERE id = $2", new_val[:250], target["id"])
            field_label = "Bio Profil"

    context.user_data.pop("admin_awaiting", None)
    await log_moderation_action(
        context,
        update.effective_user,
        "FIX_PROFILE_TYPO",
        target_tg_id=target["telegram_id"],
        details=f"{target['member_code']} ({field_label}) -> {new_val[:80]}",
    )
    await edit_tracked_panel(
        context,
        update.message,
        f"<b>✅ TYPO PROFIL DIPERBAIKI</b>\n\n"
        f"• Target: <code>{target['member_code']}</code>\n"
        f"• Bagian: <b>{field_label}</b>\n"
        f"• Nilai Baru: <b>{html.escape(new_val)}</b>",
        back_keyboard(),
    )
    return True
