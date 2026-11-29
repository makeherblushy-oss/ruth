import html
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.utils.card_generator import generate_member_card
from bot.utils.permissions import (
    get_member_record,
    is_owner,
    log_moderation_action,
    require_member,
    resolve_target_member,
)


def is_staff_record(tg_id: int, record: dict | None) -> bool:
    if is_owner(tg_id):
        return True
    if not record:
        return False
    return (record.get("hierarchy_level") or 6) <= 5


def build_member_hub_keyboard(is_staff: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("🪪 My VIP Card", callback_data="mem:card"),
            InlineKeyboardButton("👤 My Profile", callback_data="mem:profile"),
        ],
        [
            InlineKeyboardButton("✏️ Edit Nama", callback_data="mem:edit_name"),
            InlineKeyboardButton("📝 Edit Bio", callback_data="mem:edit_bio"),
        ],
        [
            InlineKeyboardButton("📋 Member Roster", callback_data="mem:roster"),
            InlineKeyboardButton("🎭 RP Character", callback_data="mem:rp_char"),
        ],
        [
            InlineKeyboardButton("📜 Circle Rules", callback_data="mem:rules"),
            InlineKeyboardButton("📚 Kamus & Panduan", callback_data="mem:dict_1"),
        ],
    ]
    if is_staff:
        rows.append([InlineKeyboardButton("⚙️ Admin Control Panel", callback_data="dash:home")])
    return InlineKeyboardMarkup(rows)


def build_profile_keyboard(is_staff: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("✏️ Edit Nama", callback_data="mem:edit_name"),
            InlineKeyboardButton("📝 Edit Bio", callback_data="mem:edit_bio"),
        ],
        [
            InlineKeyboardButton("🔄 Refresh Card", callback_data="mem:card"),
            InlineKeyboardButton("📚 Kamus", callback_data="mem:dict_1"),
        ],
        [
            InlineKeyboardButton("🏠 Main Menu", callback_data="mem:home"),
        ],
    ]
    if is_staff:
        rows.append([InlineKeyboardButton("⚙️ Admin Control Panel", callback_data="dash:home")])
    return InlineKeyboardMarkup(rows)


async def generate_next_member_code(conn) -> str:
    last_id = await conn.fetchval("SELECT COALESCE(MAX(id), 0) FROM users")
    next_num = int(last_id) + 1
    return f"{settings.member_id_prefix}-{next_num:04d}"


async def fetch_avatar_bytes(context: ContextTypes.DEFAULT_TYPE, telegram_id: int) -> bytes | None:
    try:
        photos = await context.bot.get_user_profile_photos(user_id=telegram_id, limit=1)
        if not photos.total_count or not photos.photos:
            return None
        largest_photo = photos.photos[0][-1]
        tg_file = await context.bot.get_file(largest_photo.file_id)
        data = await tg_file.download_as_bytearray()
        return bytes(data)
    except Exception:
        return None


async def get_character_name(conn, user_db_id: int) -> str | None:
    return await conn.fetchval("SELECT char_name FROM characters WHERE user_id = $1", user_db_id)


async def format_profile_caption(record: dict, warning_count: int, char_name: str | None) -> str:
    username_str = f"@{record['username']}" if record["username"] else "-"
    bio_str = html.escape(record["bio"]) if record["bio"] else "Belum diatur."
    join_str = record["joined_at"].strftime("%d %b %Y")
    char_line = f"• RP Character: <b>{html.escape(char_name)}</b>\n" if char_name else ""
    return (
        f"<b>{settings.circle_name} • MEMBER DOSSIER</b>\n\n"
        f"• ID: <code>{record['member_code']}</code>\n"
        f"• Name: <b>{html.escape(record['display_name'])}</b>\n"
        f"• Username: {username_str}\n"
        f"• Role: <b>{html.escape(record['role_name'])}</b>\n"
        f"• Status: <b>{record['status']}</b>\n"
        f"{char_line}"
        f"• Joined: {join_str}\n"
        f"• Activity: {record['message_count']:,} msgs | Warn: {warning_count}/{settings.max_warnings}\n"
        f"• Bio: <i>{bio_str}</i>"
    )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    tg_user = update.effective_user
    record = await get_member_record(tg_user.id)
    if record:
        is_staff = is_staff_record(tg_user.id, dict(record))
        text = (
            f"<b>{settings.circle_name} • CENTRAL HUB</b>\n"
            f"<i>One circle. One standard. No unnecessary noise.</i>\n\n"
            f"• ID: <code>{record['member_code']}</code>\n"
            f"• Name: <b>{html.escape(record['display_name'])}</b>\n"
            f"• Clearance: <b>{html.escape(record['role_name'])}</b>\n\n"
            "Pilih menu di bawah ini:"
        )
        await update.message.reply_text(
            text,
            reply_markup=build_member_hub_keyboard(is_staff=is_staff),
            parse_mode="HTML",
        )
    else:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🪪 Register Sekarang (Auto-ID)", callback_data="mem:quick_register")],
                [InlineKeyboardButton("📚 Kamus & Panduan Sistem", callback_data="mem:dict_public")],
            ]
        )
        text = (
            f"<b>{settings.circle_name} • CENTRAL SYSTEM</b>\n"
            f"<i>One circle. One standard. No unnecessary noise.</i>\n\n"
            "Identitas lu belum terdaftar di sistem.\n"
            "Klik tombol di bawah untuk daftar instan memakai nama Telegram lu, "
            "atau ketik <code>/register [Nama Panggilan]</code>."
        )
        await update.message.reply_text(text, reply_markup=kb, parse_mode="HTML")


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    text = (
        f"<b>{settings.circle_name} • PANDUAN SINGKAT</b>\n\n"
        "<b>01. Identitas &amp; VIP Card</b>\n"
        "• /start — Buka Menu Utama (Tombol)\n"
        "• /register [nama] — Daftar &amp; cetak VIP Card\n"
        "• /profile — Lihat profil &amp; VIP Card\n"
        "• /card [target] — Lihat kartu anggota lain\n"
        "• /member — Daftar seluruh anggota\n"
        "• /whois [target] — Cek detail anggota\n"
        "• /setname [nama] | /setbio [bio] — Ubah profil\n\n"
        "<b>02. Roleplay &amp; Sosial</b>\n"
        "• /character Nama | Bio — Buat karakter RP\n"
        "• /mycharacter — Lihat sheet karakter\n"
        "• /claim [nama] | /claims — Klaim &amp; daftar face claim\n"
        "• /plot | /looking | /starter | /scene | /relationship\n"
        "• /startscene | /endscene — Rekam &amp; ekspor transkrip RP\n"
        "• /daily | /question | /truth | /dare | /confess | /rank | /top\n\n"
        "<b>03. Circle &amp; Admin</b>\n"
        "• /rules | /events | /attendance | /suggest | /report\n"
        "• /dashboard — Buka Panel Kontrol Admin"
    )
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📚 Buka Kamus Lengkap", callback_data="mem:dict_1")],
            [InlineKeyboardButton("🏠 Kembali ke Main Menu", callback_data="mem:home")],
        ]
    )
    await update.message.reply_text(text, reply_markup=kb, parse_mode="HTML")


async def register_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    tg_user = update.effective_user
    existing = await get_member_record(tg_user.id)
    if existing:
        await update.message.reply_text(
            f"Lu sudah terdaftar dengan ID <code>{existing['member_code']}</code>.",
            reply_markup=build_profile_keyboard(is_staff_record(tg_user.id, dict(existing))),
            parse_mode="HTML",
        )
        return

    custom_name = " ".join(context.args).strip() if context.args else ""
    display_name = (custom_name or tg_user.full_name or tg_user.first_name)[:120]

    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            member_code = await generate_next_member_code(conn)
            role_name = "Co-Founder" if is_owner(tg_user.id) else "Member"

            user_id = await conn.fetchval(
                """
                INSERT INTO users (telegram_id, member_code, username, display_name, role_id)
                VALUES (
                    $1,
                    $2,
                    $3,
                    $4,
                    (SELECT id FROM roles WHERE name = $5)
                )
                RETURNING id
                """,
                tg_user.id,
                member_code,
                tg_user.username,
                display_name,
                role_name,
            )
            await conn.execute(
                "INSERT INTO memberships (user_id, status) VALUES ($1, 'Active')",
                user_id,
            )

    new_record = await get_member_record(tg_user.id)
    await log_moderation_action(
        context,
        tg_user,
        "MEMBER_REGISTERED",
        target_tg_id=tg_user.id,
        details=f"ID: {member_code} | Name: {display_name} | Role: {role_name}",
    )

    caption = (
        f"<b>{settings.circle_name} • CREDENTIAL ISSUED</b>\n\n"
        f"• ID: <code>{member_code}</code>\n"
        f"• Name: <b>{html.escape(display_name)}</b>\n"
        f"• Role: <b>{role_name}</b>"
    )
    is_staff = is_staff_record(tg_user.id, dict(new_record) if new_record else None)
    if new_record:
        avatar_bytes = await fetch_avatar_bytes(context, tg_user.id)
        card_image = generate_member_card(dict(new_record), avatar_bytes=avatar_bytes)
        await update.message.reply_photo(
            photo=card_image,
            caption=caption,
            reply_markup=build_profile_keyboard(is_staff=is_staff),
            parse_mode="HTML",
        )
    else:
        await update.message.reply_text(caption, parse_mode="HTML")


@require_member
async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    member = context.user_data["member"]
    async with db.POOL.acquire() as conn:
        warn_count = await conn.fetchval(
            "SELECT COUNT(*) FROM warnings WHERE user_id = $1 AND active = TRUE",
            member["id"],
        )
        char_name = await get_character_name(conn, member["id"])

    avatar_bytes = await fetch_avatar_bytes(context, member["telegram_id"])
    caption = await format_profile_caption(member, int(warn_count or 0), char_name)
    card_image = generate_member_card(member, avatar_bytes=avatar_bytes, character_name=char_name)
    is_staff = is_staff_record(update.effective_user.id, member)

    await update.message.reply_photo(
        photo=card_image,
        caption=caption,
        reply_markup=build_profile_keyboard(is_staff=is_staff),
        parse_mode="HTML",
    )


@require_member
async def card_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    target = await resolve_target_member(update, context.args) or context.user_data["member"]
    target_dict = dict(target)

    async with db.POOL.acquire() as conn:
        char_name = await get_character_name(conn, target_dict["id"])

    avatar_bytes = await fetch_avatar_bytes(context, target_dict["telegram_id"])
    card_image = generate_member_card(target_dict, avatar_bytes=avatar_bytes, character_name=char_name)
    is_self = target_dict["telegram_id"] == update.effective_user.id
    kb = (
        build_profile_keyboard(is_staff_record(update.effective_user.id, target_dict))
        if is_self
        else InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main Menu", callback_data="mem:home")]])
    )
    await update.message.reply_photo(
        photo=card_image,
        caption=(
            f"<b>{settings.circle_name} • VIP CARD</b>\n"
            f"<code>{target_dict['member_code']}</code> • <b>{html.escape(target_dict['role_name'])}</b>"
        ),
        reply_markup=kb,
        parse_mode="HTML",
    )


@require_member
async def whois_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    target = await resolve_target_member(update, context.args)
    if not target:
        await update.message.reply_text(
            f"Target tidak ditemukan. Balas pesan anggota atau ketik:\n"
            f"<code>/whois @username</code> atau <code>/whois {settings.member_id_prefix}-0001</code>",
            parse_mode="HTML",
        )
        return

    target_dict = dict(target)
    async with db.POOL.acquire() as conn:
        warn_count = await conn.fetchval(
            "SELECT COUNT(*) FROM warnings WHERE user_id = $1 AND active = TRUE",
            target_dict["id"],
        )
        char_name = await get_character_name(conn, target_dict["id"])

    caption = await format_profile_caption(target_dict, int(warn_count or 0), char_name)
    await update.message.reply_text(caption, parse_mode="HTML")


@require_member
async def member_list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT u.member_code, u.display_name, r.name AS role_name, m.status
            FROM users u
            LEFT JOIN roles r ON u.role_id = r.id
            LEFT JOIN memberships m ON m.user_id = u.id
            WHERE COALESCE(m.status, 'Active') != 'Banned'
            ORDER BY r.hierarchy_level ASC, u.id ASC
            LIMIT 50
            """
        )

    if not rows:
        await update.message.reply_text("Belum ada anggota terdaftar.")
        return

    lines = [f"<b>{settings.circle_name} • ROSTER ({len(rows)})</b>\n"]
    for row in rows:
        lines.append(
            f"• <code>{row['member_code']}</code> <b>{html.escape(row['display_name'])}</b> "
            f"— {row['role_name']} [{row['status']}]"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


@require_member
async def setname_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    new_name = " ".join(context.args).strip()
    if not new_name or len(new_name) > 64:
        await update.message.reply_text("Format: <code>/setname [Nama Baru Maks 64 Karakter]</code>", parse_mode="HTML")
        return

    async with db.POOL.acquire() as conn:
        await conn.execute(
            "UPDATE users SET display_name = $1, username = $2 WHERE telegram_id = $3",
            new_name,
            update.effective_user.username,
            update.effective_user.id,
        )

    await update.message.reply_text(
        f"Display name diperbarui menjadi <b>{html.escape(new_name)}</b>.",
        parse_mode="HTML",
    )


@require_member
async def setbio_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    new_bio = " ".join(context.args).strip()
    if not new_bio or len(new_bio) > 250:
        await update.message.reply_text("Format: <code>/setbio [Bio Baru Maks 250 Karakter]</code>", parse_mode="HTML")
        return

    async with db.POOL.acquire() as conn:
        await conn.execute(
            "UPDATE users SET bio = $1 WHERE telegram_id = $2",
            new_bio,
            update.effective_user.id,
        )

    await update.message.reply_text("Bio anggota berhasil diperbarui.")


async def id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    target_user = (
        update.message.reply_to_message.from_user
        if update.message.reply_to_message and update.message.reply_to_message.from_user
        else update.effective_user
    )
    chat_id = update.effective_chat.id if update.effective_chat else "-"
    await update.message.reply_text(
        f"User ID: <code>{target_user.id}</code>\nChat ID: <code>{chat_id}</code>",
        parse_mode="HTML",
    )


async def check_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    record = await get_member_record(update.effective_user.id)
    if not record:
        await update.message.reply_text("Status: <b>Unregistered</b>. Ketik /register untuk mendaftar.", parse_mode="HTML")
        return

    await update.message.reply_text(
        f"Member ID: <code>{record['member_code']}</code>\n"
        f"Role: <b>{record['role_name']}</b>\n"
        f"Status: <b>{record['status']}</b>",
        parse_mode="HTML",
    )


@require_member
async def leave_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    tg_user = update.effective_user
    if is_owner(tg_user.id):
        await update.message.reply_text("Pemegang OWNER_ID tidak dapat menggunakan /leave.")
        return

    member = context.user_data["member"]
    async with db.POOL.acquire() as conn:
        await conn.execute(
            "UPDATE memberships SET status = 'Inactive', updated_by = $1, updated_at = NOW() WHERE user_id = $2",
            tg_user.id,
            member["id"],
        )

    await log_moderation_action(
        context,
        tg_user,
        "MEMBER_LEFT",
        target_tg_id=tg_user.id,
        details=f"{member['member_code']} keluar dari circle.",
    )
    await update.message.reply_text(f"Keanggotaan <code>{member['member_code']}</code> dinonaktifkan.", parse_mode="HTML")

    try:
        await context.bot.ban_chat_member(chat_id=settings.main_group_id, user_id=tg_user.id)
        await context.bot.unban_chat_member(chat_id=settings.main_group_id, user_id=tg_user.id)
    except Exception:
        pass
