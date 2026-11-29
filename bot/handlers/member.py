import html
import inspect
from telegram import Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.member_callbacks import member_home_keyboard
from bot.utils.card_generator import generate_member_card
from bot.utils.permissions import (
    get_member_record,
    is_owner,
    require_member,
    resolve_target_member,
)


def _render_card_buffer(rec: dict, char_name: str | None):
    """Memanggil generate_member_card dengan parameter member yang lengkap."""
    status_val = rec.get("membership_status") or rec.get("status") or "Active"
    member_payload = {
        **rec,
        "member_code": rec.get("member_code") or f"{settings.member_id_prefix}-0001",
        "display_name": rec.get("display_name") or "Member",
        "role_name": rec.get("role_name") or "Member",
        "status": status_val,
        "membership_status": status_val,
        "bio": rec.get("bio") or "-",
        "message_count": rec.get("message_count") or 0,
        "char_name": char_name,
        "character_name": char_name,
    }
    candidate_kwargs = {
        "member": member_payload,
        "member_data": member_payload,
        "record": member_payload,
        "member_code": member_payload["member_code"],
        "display_name": member_payload["display_name"],
        "role_name": member_payload["role_name"],
        "status": status_val,
        "joined_at": rec.get("joined_at"),
        "character_name": char_name,
        "char_name": char_name,
        "bio": member_payload["bio"],
        "message_count": member_payload["message_count"],
    }
    sig = inspect.signature(generate_member_card)
    filtered = {k: v for k, v in candidate_kwargs.items() if k in sig.parameters}
    return generate_member_card(**filtered)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return

    user = update.effective_user
    raw_rec = await get_member_record(user.id)

    if not raw_rec:
        await update.message.reply_text(
            f"<b>{settings.circle_name} • SYSTEM ACCESS</b>\n\n"
            f"Halo, <b>{html.escape(user.first_name)}</b>.\n"
            "Identitas kamu belum terdaftar di database circle.\n\n"
            "Ketik <code>/register</code> untuk membuat Member ID dan membuka akses menu.",
            parse_mode="HTML",
        )
        return

    rec = dict(raw_rec)
    sent = await update.message.reply_text(
        f"<b>{settings.circle_name} • MEMBER HUB</b>\n\n"
        f"• ID: <code>{rec.get('member_code')}</code>\n"
        f"• Nama: <b>{html.escape(rec.get('display_name') or user.full_name)}</b>\n"
        f"• Role: <b>{html.escape(rec.get('role_name') or 'Member')}</b>\n\n"
        "Pilih menu cepat di bawah ini atau ketik <code>/help</code> untuk daftar perintah:",
        reply_markup=member_home_keyboard(),
        parse_mode="HTML",
    )
    context.user_data["ui_panel_msg_id"] = sent.message_id
    context.user_data["ui_panel_chat_id"] = sent.chat_id


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    text = (
        f"<b>{settings.circle_name} • PANDUAN PERINTAH</b>\n\n"
        "<b>1. Identitas &amp; Profil</b>\n"
        "• <code>/register</code> Mendaftar sebagai anggota resmi circle\n"
        "• <code>/start</code> Membuka menu tombol interaktif\n"
        "• <code>/profile</code> Melihat kartu biodata dan statistik akun\n"
        "• <code>/card</code> Mencetak gambar VIP Membership Card\n"
        "• <code>/setname [Nama]</code> Mengubah nama tampilan profil\n"
        "• <code>/setbio [Bio]</code> Mengubah bio singkat profil\n"
        "• <code>/member</code> Melihat daftar anggota terdaftar\n"
        "• <code>/whois [@user/ID]</code> Mengecek identitas anggota lain\n"
        "• <code>/id</code> Menampilkan Telegram ID dan Member ID\n\n"
        "<b>2. Aktivitas &amp; Sosial</b>\n"
        "• <code>/rules</code> Membaca peraturan resmi circle\n"
        "• <code>/staff</code> Melihat jajaran pengurus aktif\n"
        "• <code>/events</code> Melihat jadwal agenda mendatang\n"
        "• <code>/attendance [ID]</code> Konfirmasi kehadiran event\n"
        "• <code>/rank</code> &amp; <code>/top</code> Mengecek peringkat keaktifan\n"
        "• <code>/daily</code>, <code>/quote</code>, <code>/truth</code>, <code>/dare</code> Interaksi harian\n"
        "• <code>/confess [Pesan]</code> Mengirim pesan anonim ke grup\n"
        "• <code>/suggest [Ide]</code> &amp; <code>/complaint [Keluhan]</code> Lapor ke pengurus\n\n"
        "<b>3. Roleplay &amp; Karakter</b>\n"
        "• <code>/character Nama | Bio</code> Mengatur profil karakter RP\n"
        "• <code>/mycharacter</code> Melihat detail karakter milikmu\n"
        "• <code>/claim [Nama FC]</code> Mengunci Face Claim eksklusif\n"
        "• <code>/claims</code> Melihat daftar Face Claim yang sudah dipakai\n"
        "• <code>/plot</code>, <code>/looking</code>, <code>/starter</code> Mencari partner RP\n"
        "• <code>/startscene</code> &amp; <code>/endscene</code> Merekam arsip adegan RP\n\n"
        "<b>4. Panel Khusus Pengurus</b>\n"
        "• <code>/dashboard</code> Membuka panel kontrol admin dan moderator"
    )
    await update.message.reply_text(text, parse_mode="HTML")


async def register_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    user = update.effective_user
    existing = await get_member_record(user.id)
    if existing:
        rec = dict(existing)
        await update.message.reply_text(
            f"Kamu sudah terdaftar dengan ID <code>{rec.get('member_code')}</code> "
            f"(<b>{html.escape(rec.get('display_name') or user.full_name)}</b>).",
            parse_mode="HTML",
        )
        return

    default_role_name = "Co-Founder" if is_owner(user.id) else "Member"
    display_name = (user.full_name or user.first_name or "Member")[:64]

    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            role_id = await conn.fetchval(
                "SELECT id FROM roles WHERE name = $1",
                default_role_name,
            )
            if not role_id:
                role_id = await conn.fetchval("SELECT id FROM roles ORDER BY hierarchy_level DESC LIMIT 1")

            new_user_id = await conn.fetchval(
                """
                INSERT INTO users (telegram_id, username, display_name, role_id)
                VALUES ($1, $2, $3, $4)
                RETURNING id
                """,
                user.id,
                user.username,
                display_name,
                role_id,
            )
            member_code = f"{settings.member_id_prefix}-{new_user_id:04d}"
            await conn.execute(
                "UPDATE users SET member_code = $1 WHERE id = $2",
                member_code,
                new_user_id,
            )
            await conn.execute(
                "INSERT INTO memberships (user_id, status) VALUES ($1, 'Active')",
                new_user_id,
            )

    await update.message.reply_text(
        f"<b>✅ REGISTRASI BERHASIL</b>\n\n"
        f"• Member ID: <code>{member_code}</code>\n"
        f"• Nama: <b>{html.escape(display_name)}</b>\n"
        f"• Jabatan: <b>{default_role_name}</b>\n\n"
        "Ketik <code>/card</code> untuk melihat VIP Card atau <code>/start</code> untuk membuka menu.",
        parse_mode="HTML",
    )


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

    rec = dict(context.user_data["member"])
    async with db.POOL.acquire() as conn:
        char_name = await conn.fetchval(
            "SELECT char_name FROM characters WHERE user_id = $1",
            rec["id"],
        )

    card_buf = _render_card_buffer(rec, char_name)
    await update.message.reply_photo(
        photo=card_buf,
        caption=(
            f"<b>{settings.circle_name} • VIP MEMBERSHIP CARD</b>\n"
            f"ID: <code>{rec.get('member_code')}</code> • <b>{html.escape(rec.get('display_name') or 'Member')}</b>"
        ),
        parse_mode="HTML",
    )


@require_member
async def member_list_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        total = await conn.fetchval("SELECT COUNT(*) FROM users")
        rows = await conn.fetch(
            """
            SELECT u.member_code, u.display_name, r.name AS role_name
            FROM users u
            JOIN roles r ON u.role_id = r.id
            ORDER BY u.id ASC
            LIMIT 25
            """
        )

    lines = [
        f"• <code>{r['member_code']}</code> <b>{html.escape(r['display_name'])}</b> ({html.escape(r['role_name'])})"
        for r in rows
    ] or ["• Belum ada anggota terdaftar."]

    await update.message.reply_text(
        f"<b>{settings.circle_name} • DAFTAR ANGGOTA ({total})</b>\n\n" + "\n".join(lines),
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
