import html
import inspect
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.dashboard import get_dynamic_setting
from bot.utils.card_generator import generate_member_card
from bot.utils.permissions import get_member_record
from bot.utils.ui_helper import edit_tracked_panel, smart_render


def member_home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🪪 Profil Saya", callback_data="mem:profile"),
                InlineKeyboardButton("💳 VIP Card", callback_data="mem:card"),
            ],
            [
                InlineKeyboardButton("🏆 Rank & Top", callback_data="mem:rank"),
                InlineKeyboardButton("📜 Peraturan", callback_data="mem:rules"),
            ],
            [
                InlineKeyboardButton("👑 Daftar Staff", callback_data="mem:staff"),
                InlineKeyboardButton("🎭 Karakter RP", callback_data="mem:char"),
            ],
            [
                InlineKeyboardButton("✏️ Edit Nama", callback_data="mem:edit_name"),
                InlineKeyboardButton("📝 Edit Bio", callback_data="mem:edit_bio"),
            ],
        ]
    )


def _back_to_member_kb(extra: list[list[InlineKeyboardButton]] | None = None) -> InlineKeyboardMarkup:
    rows = list(extra) if extra else []
    rows.append([InlineKeyboardButton("⬅ Kembali ke Menu", callback_data="mem:home")])
    return InlineKeyboardMarkup(rows)


def _build_card_safely(rec: dict, char_name: str | None):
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


async def member_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.from_user or not query.data:
        return

    if db.POOL is None:
        await query.answer("Database belum siap.", show_alert=True)
        return

    raw_record = await get_member_record(query.from_user.id)
    if not raw_record:
        await query.answer("Kamu belum terdaftar. Ketik /register terlebih dahulu.", show_alert=True)
        return

    rec = dict(raw_record)
    action = query.data
    context.user_data.pop("mem_awaiting", None)

    if action == "mem:home":
        await query.answer()
        text = (
            f"<b>{settings.circle_name} • MEMBER HUB</b>\n\n"
            f"• ID: <code>{rec.get('member_code')}</code>\n"
            f"• Nama: <b>{html.escape(rec.get('display_name') or 'Member')}</b>\n"
            f"• Role: <b>{html.escape(rec.get('role_name') or 'Member')}</b>\n\n"
            "Pilih menu di bawah ini:"
        )
        await smart_render(query, context, text, member_home_keyboard())

    elif action == "mem:profile":
        await query.answer()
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
        text = (
            f"<b>{settings.circle_name} • IDENTITAS ANGGOTA</b>\n\n"
            f"• Member ID: <code>{rec.get('member_code')}</code>\n"
            f"• Nama: <b>{html.escape(rec.get('display_name') or 'Member')}</b>\n"
            f"• Role: <b>{html.escape(rec.get('role_name') or 'Member')}</b>\n"
            f"• Status: <b>{html.escape(status_val)}</b>\n"
            f"• Total Pesan: <b>{msg_cnt:,}</b>\n"
            f"• Warning: <b>{warn_cnt}/{settings.max_warnings}</b>\n"
            f"• Karakter RP: <b>{html.escape(char_name or '-')}</b>\n"
            f"• Face Claim: <b>{html.escape(face_name or '-')}</b>\n"
            f"• Bio: <i>{html.escape(rec.get('bio') or '-')}</i>"
        )
        await smart_render(query, context, text, _back_to_member_kb())

    elif action == "mem:card":
        await query.answer("Mencetak VIP Card...")
        async with db.POOL.acquire() as conn:
            char_name = await conn.fetchval(
                "SELECT char_name FROM characters WHERE user_id = $1",
                rec["id"],
            )

        card_buf = _build_card_safely(rec, char_name)
        chat_id = query.message.chat_id if query.message else query.from_user.id
        if query.message:
            try:
                await query.message.delete()
            except Exception:
                pass

        sent_photo = await context.bot.send_photo(
            chat_id=chat_id,
            photo=card_buf,
            caption=(
                f"<b>{settings.circle_name} • VIP MEMBERSHIP CARD</b>\n"
                f"ID: <code>{rec.get('member_code')}</code> • <b>{html.escape(rec.get('display_name') or 'Member')}</b>"
            ),
            reply_markup=_back_to_member_kb(),
            parse_mode="HTML",
        )
        context.user_data["ui_panel_msg_id"] = sent_photo.message_id
        context.user_data["ui_panel_chat_id"] = sent_photo.chat_id

    elif action == "mem:rank":
        await query.answer()
        msg_cnt = rec.get("message_count") or 0
        async with db.POOL.acquire() as conn:
            my_pos = await conn.fetchval(
                "SELECT COUNT(*) + 1 FROM users WHERE message_count > $1",
                msg_cnt,
            )
            top_rows = await conn.fetch(
                "SELECT member_code, display_name, message_count FROM users ORDER BY message_count DESC, id ASC LIMIT 5"
            )

        top_lines = [
            f"<b>#{i}</b> <code>{r['member_code']}</code> {html.escape(r['display_name'])} ({r['message_count']:,})"
            for i, r in enumerate(top_rows, start=1)
        ]
        text = (
            f"<b>{settings.circle_name} • PERINGKAT AKTIVITAS</b>\n\n"
            f"• Peringkat Kamu: <b>#{my_pos}</b> ({msg_cnt:,} pesan)\n\n"
            f"<b>Top 5 Teraktif:</b>\n" + "\n".join(top_lines)
        )
        await smart_render(query, context, text, _back_to_member_kb())

    elif action == "mem:rules":
        await query.answer()
        async with db.POOL.acquire() as conn:
            rules_text = await get_dynamic_setting(conn, "circle_rules")

        body = rules_text or (
            "1. Jaga etika, kedewasaan, dan saling menghormati antar anggota.\n"
            "2. Dilarang spam, tautan eksternal liar, atau ujaran kasar.\n"
            "3. Hormati batas karakter (IC vs OOC) saat sesi roleplay."
        )
        text = f"<b>{settings.circle_name} • PERATURAN CIRCLE</b>\n\n{html.escape(body)}"
        await smart_render(query, context, text, _back_to_member_kb())

    elif action == "mem:staff":
        await query.answer()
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
        ] or ["• Belum ada staff terdaftar."]
        text = f"<b>{settings.circle_name} • JAJARAN STAFF</b>\n\n" + "\n".join(lines)
        await smart_render(query, context, text, _back_to_member_kb())

    elif action == "mem:char":
        await query.answer()
        async with db.POOL.acquire() as conn:
            char = await conn.fetchrow("SELECT char_name, bio FROM characters WHERE user_id = $1", rec["id"])
            fc = await conn.fetchval("SELECT face_name FROM faceclaims WHERE user_id = $1", rec["id"])

        text = (
            f"<b>{settings.circle_name} • KARAKTER ROLEPLAY</b>\n\n"
            f"• Nama Karakter: <b>{html.escape(char['char_name'] if char else 'Belum diatur')}</b>\n"
            f"• Face Claim: <b>{html.escape(fc or 'Belum diklaim')}</b>\n"
            f"• Bio Karakter: <i>{html.escape(char['bio'] if char else '-')}</i>\n\n"
            "<i>Atur via /character Nama | Bio dan /claim Nama FC</i>"
        )
        await smart_render(query, context, text, _back_to_member_kb())

    elif action == "mem:edit_name":
        await query.answer()
        context.user_data["mem_awaiting"] = "edit_name"
        cancel_kb = InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="mem:home")]])
        await smart_render(
            query,
            context,
            "<b>✏️ UBAH NAMA TAMPILAN</b>\n\nKetik dan kirim <b>Nama Baru</b> kamu sekarang (maksimal 64 karakter):",
            cancel_kb,
        )

    elif action == "mem:edit_bio":
        await query.answer()
        context.user_data["mem_awaiting"] = "edit_bio"
        cancel_kb = InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="mem:home")]])
        await smart_render(
            query,
            context,
            "<b>📝 UBAH BIO PROFIL</b>\n\nKetik dan kirim <b>Bio Baru</b> kamu sekarang (maksimal 250 karakter):",
            cancel_kb,
        )


async def handle_member_interactive_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Memproses input nama/bio baru lalu me-replace panel lama tanpa menambah bubble baru."""
    mode = context.user_data.get("mem_awaiting")
    if not mode or not update.message or not update.effective_user or not update.message.text:
        return False

    if db.POOL is None:
        return False

    raw_record = await get_member_record(update.effective_user.id)
    if not raw_record:
        context.user_data.pop("mem_awaiting", None)
        return False

    rec = dict(raw_record)
    new_val = update.message.text.strip()
    try:
        await update.message.delete()
    except Exception:
        pass

    if mode == "edit_name":
        if len(new_val) > 64:
            await edit_tracked_panel(
                context,
                update.message,
                "<b>⚠️ Terlalu Panjang</b>\n\nNama tampilan maksimal 64 karakter. Kirim ulang nama yang lebih singkat:",
                InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="mem:home")]]),
            )
            return True

        async with db.POOL.acquire() as conn:
            await conn.execute("UPDATE users SET display_name = $1 WHERE id = $2", new_val, rec["id"])

        context.user_data.pop("mem_awaiting", None)
        await edit_tracked_panel(
            context,
            update.message,
            f"<b>✅ NAMA DIPERBARUI</b>\n\nNama tampilan kamu sekarang adalah <b>{html.escape(new_val)}</b>.",
            _back_to_member_kb(),
        )
        return True

    if mode == "edit_bio":
        if len(new_val) > 250:
            await edit_tracked_panel(
                context,
                update.message,
                "<b>⚠️ Terlalu Panjang</b>\n\nBio maksimal 250 karakter. Kirim ulang bio yang lebih singkat:",
                InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="mem:home")]]),
            )
            return True

        async with db.POOL.acquire() as conn:
            await conn.execute("UPDATE users SET bio = $1 WHERE id = $2", new_val, rec["id"])

        context.user_data.pop("mem_awaiting", None)
        await edit_tracked_panel(
            context,
            update.message,
            f"<b>✅ BIO DIPERBARUI</b>\n\n<i>{html.escape(new_val)}</i>",
            _back_to_member_kb(),
        )
        return True

    return False
