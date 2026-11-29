import html
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.member import (
    build_member_hub_keyboard,
    build_profile_keyboard,
    fetch_avatar_bytes,
    format_profile_caption,
    generate_next_member_code,
    get_character_name,
    is_staff_record,
)
from bot.utils.card_generator import generate_member_card
from bot.utils.permissions import get_member_record, is_owner


async def member_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Menangani seluruh tombol interaktif anggota (mem:*)."""
    query = update.callback_query
    if not query or not query.from_user or not query.data:
        return

    tg_user = query.from_user
    action = query.data

    if action == "mem:dict_public":
        await query.answer()
        kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🪪 Register Sekarang", callback_data="mem:quick_register")]]
        )
        await query.edit_message_text(
            f"<b>📚 KAMUS SINGKAT {settings.circle_name}</b>\n\n"
            "• <b>Member ID</b> — Kode identitas unik resmi anggota (contoh: <code>RTH-0001</code>).\n"
            "• <b>VIP Card</b> — Kartu identitas digital otomatis berisi foto profil Telegram, nama, role, dan bio.\n"
            "• <b>Clearance / Role</b> — Tingkatan jabatan dari Member hingga Co-Founder / Founder.\n"
            "• <b>Face Claim (FC)</b> — Klaim visual karakter roleplay agar tidak dipakai ganda oleh anggota lain.\n\n"
            "Klik tombol di bawah untuk mendaftar dan mencetak kartu lu:",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return

    if action == "mem:quick_register":
        if db.POOL is None:
            await query.answer("Database tidak terhubung.", show_alert=True)
            return
        existing = await get_member_record(tg_user.id)
        if existing:
            await query.answer("Lu sudah terdaftar!")
            return

        display_name = (tg_user.full_name or tg_user.first_name)[:120]
        async with db.POOL.acquire() as conn:
            async with conn.transaction():
                member_code = await generate_next_member_code(conn)
                role_name = "Co-Founder" if is_owner(tg_user.id) else "Member"
                user_id = await conn.fetchval(
                    """
                    INSERT INTO users (telegram_id, member_code, username, display_name, role_id)
                    VALUES ($1, $2, $3, $4, (SELECT id FROM roles WHERE name = $5))
                    RETURNING id
                    """,
                    tg_user.id,
                    member_code,
                    tg_user.username,
                    display_name,
                    role_name,
                )
                await conn.execute("INSERT INTO memberships (user_id, status) VALUES ($1, 'Active')", user_id)

        await query.answer("Registrasi berhasil!")
        new_rec = await get_member_record(tg_user.id)
        if new_rec and query.message:
            avatar_bytes = await fetch_avatar_bytes(context, tg_user.id)
            card_img = generate_member_card(dict(new_rec), avatar_bytes=avatar_bytes)
            await query.message.reply_photo(
                photo=card_img,
                caption=(
                    f"<b>{settings.circle_name} • CREDENTIAL ISSUED</b>\n\n"
                    f"• ID: <code>{member_code}</code>\n"
                    f"• Name: <b>{html.escape(display_name)}</b>\n"
                    f"• Role: <b>{role_name}</b>"
                ),
                reply_markup=build_profile_keyboard(is_staff_record(tg_user.id, dict(new_rec))),
                parse_mode="HTML",
            )
        return

    record = await get_member_record(tg_user.id)
    if not record:
        await query.answer("Ketik /register terlebih dahulu.", show_alert=True)
        return

    rec_dict = dict(record)
    is_staff = is_staff_record(tg_user.id, rec_dict)

    if action == "mem:cancel_input":
        context.user_data.pop("mem_awaiting", None)
        await query.answer("Dibatalkan.")
        await query.edit_message_text(
            f"<b>{settings.circle_name} • CENTRAL HUB</b>\n\nPilih menu di bawah ini:",
            reply_markup=build_member_hub_keyboard(is_staff=is_staff),
            parse_mode="HTML",
        )
        return

    if action == "mem:home":
        await query.answer()
        text = (
            f"<b>{settings.circle_name} • CENTRAL HUB</b>\n\n"
            f"• ID: <code>{rec_dict['member_code']}</code>\n"
            f"• Name: <b>{html.escape(rec_dict['display_name'])}</b>\n"
            f"• Clearance: <b>{html.escape(rec_dict['role_name'])}</b>\n\n"
            "Pilih menu di bawah ini:"
        )
        if query.message and query.message.photo:
            await query.message.reply_text(
                text,
                reply_markup=build_member_hub_keyboard(is_staff=is_staff),
                parse_mode="HTML",
            )
        else:
            await query.edit_message_text(
                text,
                reply_markup=build_member_hub_keyboard(is_staff=is_staff),
                parse_mode="HTML",
            )
        return

    if action in ("mem:card", "mem:profile"):
        await query.answer("Memuat VIP Card...")
        if db.POOL is None or not query.message:
            return
        async with db.POOL.acquire() as conn:
            warn_count = await conn.fetchval(
                "SELECT COUNT(*) FROM warnings WHERE user_id = $1 AND active = TRUE",
                rec_dict["id"],
            )
            char_name = await get_character_name(conn, rec_dict["id"])

        avatar_bytes = await fetch_avatar_bytes(context, tg_user.id)
        card_img = generate_member_card(rec_dict, avatar_bytes=avatar_bytes, character_name=char_name)
        caption = await format_profile_caption(rec_dict, int(warn_count or 0), char_name)
        await query.message.reply_photo(
            photo=card_img,
            caption=caption,
            reply_markup=build_profile_keyboard(is_staff=is_staff),
            parse_mode="HTML",
        )
        return

    if action == "mem:edit_name":
        context.user_data["mem_awaiting"] = "name"
        await query.answer()
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="mem:cancel_input")]])
        if query.message:
            await query.message.reply_text(
                f"<b>✏️ EDIT DISPLAY NAME ({rec_dict['member_code']})</b>\n\n"
                "Ketik dan kirim nama baru lu sekarang (maksimal 64 karakter):",
                reply_markup=kb,
                parse_mode="HTML",
            )
        return

    if action == "mem:edit_bio":
        context.user_data["mem_awaiting"] = "bio"
        await query.answer()
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="mem:cancel_input")]])
        if query.message:
            await query.message.reply_text(
                f"<b>📝 EDIT BIO ({rec_dict['member_code']})</b>\n\n"
                "Ketik dan kirim bio baru lu sekarang (maksimal 250 karakter):",
                reply_markup=kb,
                parse_mode="HTML",
            )
        return

    if action == "mem:roster":
        await query.answer()
        if db.POOL is None or not query.message:
            return
        async with db.POOL.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT u.member_code, u.display_name, r.name AS role_name
                FROM users u
                LEFT JOIN roles r ON u.role_id = r.id
                LEFT JOIN memberships m ON m.user_id = u.id
                WHERE COALESCE(m.status, 'Active') != 'Banned'
                ORDER BY r.hierarchy_level ASC, u.id ASC
                LIMIT 40
                """
            )
        lines = [f"<b>📋 MEMBER ROSTER ({len(rows)})</b>\n"]
        for r in rows:
            lines.append(
                f"• <code>{r['member_code']}</code> <b>{html.escape(r['display_name'])}</b> — {r['role_name']}"
            )
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main Menu", callback_data="mem:home")]])
        await query.message.reply_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")
        return

    if action == "mem:rp_char":
        await query.answer()
        if db.POOL is None or not query.message:
            return
        async with db.POOL.acquire() as conn:
            char = await conn.fetchrow("SELECT char_name, bio FROM characters WHERE user_id = $1", rec_dict["id"])
            fc = await conn.fetchval("SELECT face_name FROM faceclaims WHERE user_id = $1", rec_dict["id"])
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📚 Panduan Roleplay", callback_data="mem:dict_2")],
                [InlineKeyboardButton("🏠 Main Menu", callback_data="mem:home")],
            ]
        )
        if not char:
            await query.message.reply_text(
                "<b>🎭 KARAKTER ROLEPLAY</b>\n\n"
                "Lu belum membuat karakter RP.\n"
                "Ketik: <code>/character Nama Karakter | Bio Singkat</code>",
                reply_markup=kb,
                parse_mode="HTML",
            )
        else:
            await query.message.reply_text(
                f"<b>🎭 DOSSIER KARAKTER RP</b>\n\n"
                f"• Character: <b>{html.escape(char['char_name'])}</b>\n"
                f"• Face Claim: <b>{html.escape(fc or 'Belum diklaim')}</b>\n"
                f"• Bio: <i>{html.escape(char['bio'] or '-')}</i>",
                reply_markup=kb,
                parse_mode="HTML",
            )
        return

    if action == "mem:rules":
        await query.answer()
        if db.POOL is None or not query.message:
            return
        async with db.POOL.acquire() as conn:
            rules_text = await conn.fetchval("SELECT value FROM bot_settings WHERE key = 'circle_rules'")
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Main Menu", callback_data="mem:home")]])
        await query.message.reply_text(
            f"<b>📜 PERATURAN RESMI {settings.circle_name}</b>\n\n"
            f"{html.escape(rules_text or '1. Jaga etika dan saling menghormati.\n2. Dilarang spam, tautan liar, atau kata kasar.\n3. Ikuti arahan jajaran staff.')}",
            reply_markup=kb,
            parse_mode="HTML",
        )
        return

    if action == "mem:dict_1":
        await query.answer()
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("Halaman 2: Roleplay & Sosial »", callback_data="mem:dict_2")],
                [InlineKeyboardButton("🏠 Main Menu", callback_data="mem:home")],
            ]
        )
        text = (
            f"<b>📚 KAMUS &amp; PANDUAN (1/2) — IDENTITAS &amp; ATURAN</b>\n\n"
            "<b>1. Istilah Sistem:</b>\n"
            "• <b>Member ID</b> — Kode identitas unik resmi anggota (contoh: <code>RTH-0001</code>).\n"
            "• <b>VIP Card</b> — Kartu identitas digital otomatis berisi foto profil Telegram, nama, role, dan bio.\n"
            "• <b>Clearance</b> — Tingkatan jabatan (Member, Moderator, Administrator, Head Admin, Co-Founder, Founder).\n"
            "• <b>Warning</b> — Poin pelanggaran otomatis/manual. Jika mencapai batas maksimal, akun akan ditinjau atau dibatasi.\n\n"
            "<b>2. Perintah Profil &amp; Umum:</b>\n"
            "• <code>/start</code> — Membuka pusat tombol utama.\n"
            "• <code>/profile</code> — Menampilkan VIP Card dan statistik pesan.\n"
            "• <code>/card @user</code> — Mencetak VIP Card milik anggota lain.\n"
            "• <code>/whois @user</code> — Melihat informasi lengkap anggota.\n"
            "• <code>/report [alasan]</code> — Balas pesan pelanggar untuk melapor ke staff."
        )
        if query.message and query.message.photo:
            await query.message.reply_text(text, reply_markup=kb, parse_mode="HTML")
        else:
            await query.edit_message_text(text, reply_markup=kb, parse_mode="HTML")
        return

    if action == "mem:dict_2":
        await query.answer()
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("« Halaman 1: Identitas & Aturan", callback_data="mem:dict_1")],
                [InlineKeyboardButton("🏠 Main Menu", callback_data="mem:home")],
            ]
        )
        text = (
            f"<b>📚 KAMUS &amp; PANDUAN (2/2) — ROLEPLAY &amp; SOSIAL</b>\n\n"
            "<b>1. Istilah Roleplay:</b>\n"
            "• <b>Character Sheet</b> — Identitas karakter fiksi yang lu mainkan (otomatis muncul di VIP Card).\n"
            "• <b>Face Claim (FC)</b> — Klaim visual/wajah karakter agar tidak ada dua anggota memakai visual yang sama.\n"
            "• <b>Scene Recorder</b> — Fitur perekam sesi RP otomatis yang hasil akhirnya bisa diunduh sebagai file teks <code>.txt</code>.\n\n"
            "<b>2. Perintah Roleplay &amp; Interaksi:</b>\n"
            "• <code>/character Nama | Bio</code> — Membuat atau mengubah karakter RP.\n"
            "• <code>/claim Nama Visual</code> — Mengunci Face Claim.\n"
            "• <code>/claims</code> — Melihat daftar seluruh Face Claim yang sudah diambil.\n"
            "• <code>/plot [premis]</code> &amp; <code>/looking</code> — Mencari lawan main RP.\n"
            "• <code>/startscene [Judul]</code> &amp; <code>/endscene</code> — Mulai dan ekspor rekaman sesi RP.\n"
            "• <code>/daily</code>, <code>/truth</code>, <code>/dare</code>, <code>/confess [pesan]</code> — Fitur interaksi harian."
        )
        if query.message and query.message.photo:
            await query.message.reply_text(text, reply_markup=kb, parse_mode="HTML")
        else:
            await query.edit_message_text(text, reply_markup=kb, parse_mode="HTML")
        return


async def handle_member_interactive_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or not update.message.text:
        return
    if db.POOL is None:
        return

    mode = context.user_data.get("mem_awaiting")
    if not mode:
        return

    tg_user = update.effective_user
    record = await get_member_record(tg_user.id)
    if not record:
        context.user_data.pop("mem_awaiting", None)
        return

    val = update.message.text.strip()
    if mode == "name":
        if len(val) > 64:
            await update.message.reply_text("Nama terlalu panjang (maks 64 karakter). Kirim ulang:")
            return
        async with db.POOL.acquire() as conn:
            await conn.execute(
                "UPDATE users SET display_name = $1, username = $2 WHERE telegram_id = $3",
                val,
                tg_user.username,
                tg_user.id,
            )
        context.user_data.pop("mem_awaiting", None)
        updated = await get_member_record(tg_user.id)
        if updated:
            avatar_bytes = await fetch_avatar_bytes(context, tg_user.id)
            async with db.POOL.acquire() as conn:
                char_name = await get_character_name(conn, updated["id"])
            card_img = generate_member_card(dict(updated), avatar_bytes=avatar_bytes, character_name=char_name)
            await update.message.reply_photo(
                photo=card_img,
                caption=f"Nama diperbarui menjadi <b>{html.escape(val)}</b>.",
                reply_markup=build_profile_keyboard(is_staff_record(tg_user.id, dict(updated))),
                parse_mode="HTML",
            )
    elif mode == "bio":
        if len(val) > 250:
            await update.message.reply_text("Bio terlalu panjang (maks 250 karakter). Kirim ulang:")
            return
        async with db.POOL.acquire() as conn:
            await conn.execute(
                "UPDATE users SET bio = $1 WHERE telegram_id = $2",
                val,
                tg_user.id,
            )
        context.user_data.pop("mem_awaiting", None)
        updated = await get_member_record(tg_user.id)
        if updated:
            avatar_bytes = await fetch_avatar_bytes(context, tg_user.id)
            async with db.POOL.acquire() as conn:
                char_name = await get_character_name(conn, updated["id"])
            card_img = generate_member_card(dict(updated), avatar_bytes=avatar_bytes, character_name=char_name)
            await update.message.reply_photo(
                photo=card_img,
                caption="Bio berhasil diperbarui dan dicetak ulang pada VIP Card.",
                reply_markup=build_profile_keyboard(is_staff_record(tg_user.id, dict(updated))),
                parse_mode="HTML",
            )
