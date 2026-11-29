import html
import io
import random
from datetime import datetime
from zoneinfo import ZoneInfo
from telegram import Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.utils.permissions import get_member_record, require_member

_ACTIVE_SCENES: dict[int, dict] = {}

_SCENE_SETTINGS: list[str] = [
    "Rooftop gedung pencakar langit pukul 02:15 dini hari di bawah hujan tipis tanpa payung.",
    "Ruang arsip pribadi bercahaya lampu meja redup dengan dua berkas rahasia di atas meja.",
    "Koridor stasiun bawah tanah terakhir setelah kereta penghabisan baru saja berangkat.",
    "Balkon lantai atas sebuah gala malam yang sunyi, jauh dari keramaian tamu.",
]

_STARTERS: list[str] = [
    "Ia menatap layar ponsel yang baru saja padam, lalu menghela napas pelan. “Kau datang lebih lambat dari kesepakatan awal.”",
    "Dua cangkir kopi hitam di atas meja sudah nyaris dingin ketika pintu ruangan akhirnya terbuka tanpa suara.",
    "“Jika kau berniat membatalkan rencana malam ini,” ujarnya tanpa menoleh, “katakan sekarang sebelum semuanya terlambat.”",
]


@require_member
async def character_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    raw = " ".join(context.args).strip()
    if not raw:
        await update.message.reply_text(
            "Format: <code>/character Nama Karakter | Bio Singkat Karakter</code>",
            parse_mode="HTML",
        )
        return

    if "|" in raw:
        char_name, char_bio = [p.strip() for p in raw.split("|", 1)]
    else:
        char_name, char_bio = raw, "-"

    if not char_name or len(char_name) > 80:
        await update.message.reply_text("Nama karakter maksimal 80 karakter.")
        return

    member = context.user_data["member"]
    async with db.POOL.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO characters (user_id, char_name, bio)
            VALUES ($1, $2, $3)
            ON CONFLICT (user_id) DO UPDATE
            SET char_name = EXCLUDED.char_name, bio = EXCLUDED.bio
            """,
            member["id"],
            char_name,
            char_bio[:300],
        )

    await update.message.reply_text(
        f"<b>{settings.circle_name} • CHARACTER REGISTERED</b>\n\n"
        f"• Owner: <code>{member['member_code']}</code>\n"
        f"• Character: <b>{html.escape(char_name)}</b>\n"
        f"• Bio: <i>{html.escape(char_bio[:300])}</i>\n\n"
        "<i>Nama karakter otomatis ditampilkan pada VIP Card (/card).</i>",
        parse_mode="HTML",
    )


@require_member
async def mycharacter_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    member = context.user_data["member"]
    async with db.POOL.acquire() as conn:
        char = await conn.fetchrow(
            "SELECT char_name, bio FROM characters WHERE user_id = $1",
            member["id"],
        )
        fc = await conn.fetchval(
            "SELECT face_name FROM faceclaims WHERE user_id = $1",
            member["id"],
        )

    if not char:
        await update.message.reply_text(
            "Lu belum mendaftarkan karakter RP. Gunakan <code>/character Nama | Bio</code>.",
            parse_mode="HTML",
        )
        return

    await update.message.reply_text(
        f"<b>{settings.circle_name} • CHARACTER SHEET</b>\n\n"
        f"• Player: <code>{member['member_code']}</code>\n"
        f"• Character: <b>{html.escape(char['char_name'])}</b>\n"
        f"• Face Claim: <b>{html.escape(fc or 'Unclaimed')}</b>\n"
        f"• Bio: <i>{html.escape(char['bio'] or '-')}</i>",
        parse_mode="HTML",
    )


@require_member
async def claim_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    face_name = " ".join(context.args).strip()
    if not face_name or len(face_name) > 80:
        await update.message.reply_text("Format: <code>/claim [Nama Visual / Face Claim]</code>", parse_mode="HTML")
        return

    member = context.user_data["member"]
    async with db.POOL.acquire() as conn:
        taken_by = await conn.fetchrow(
            """
            SELECT u.member_code, u.display_name
            FROM faceclaims f
            JOIN users u ON f.user_id = u.id
            WHERE LOWER(f.face_name) = LOWER($1) AND f.user_id != $2
            """,
            face_name,
            member["id"],
        )
        if taken_by:
            await update.message.reply_text(
                f"Face Claim <b>{html.escape(face_name)}</b> sudah diklaim oleh "
                f"<code>{taken_by['member_code']}</code> ({html.escape(taken_by['display_name'])}).",
                parse_mode="HTML",
            )
            return

        await conn.execute(
            """
            INSERT INTO faceclaims (user_id, face_name)
            VALUES ($1, $2)
            ON CONFLICT (user_id) DO UPDATE SET face_name = EXCLUDED.face_name
            """,
            member["id"],
            face_name,
        )

    await update.message.reply_text(
        f"Face Claim <b>{html.escape(face_name)}</b> berhasil dikunci untuk <code>{member['member_code']}</code>.",
        parse_mode="HTML",
    )


@require_member
async def unclaim_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    member = context.user_data["member"]
    async with db.POOL.acquire() as conn:
        res = await conn.execute("DELETE FROM faceclaims WHERE user_id = $1", member["id"])

    if res == "DELETE 0":
        await update.message.reply_text("Lu tidak memiliki Face Claim aktif untuk dilepas.")
        return

    await update.message.reply_text("Face Claim lu telah dilepas dan tersedia kembali.")


@require_member
async def claims_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT f.face_name, u.member_code, u.display_name
            FROM faceclaims f
            JOIN users u ON f.user_id = u.id
            ORDER BY f.face_name ASC
            LIMIT 50
            """
        )

    if not rows:
        await update.message.reply_text("Belum ada Face Claim yang diklaim.")
        return

    lines = [f"<b>{settings.circle_name} • RESERVED FACE CLAIMS ({len(rows)})</b>\n"]
    for r in rows:
        lines.append(
            f"• <b>{html.escape(r['face_name'])}</b> — <code>{r['member_code']}</code> ({html.escape(r['display_name'])})"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


@require_member
async def plot_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    premise = " ".join(context.args).strip()
    if not premise:
        await update.message.reply_text("Format: <code>/plot [Premis atau Ide Alur RP]</code>", parse_mode="HTML")
        return

    member = context.user_data["member"]
    await update.message.reply_text(
        f"<b>{settings.circle_name} • RP PLOT PROPOSAL</b>\n\n"
        f"• Author: <code>{member['member_code']}</code> (<b>{html.escape(member['display_name'])}</b>)\n"
        f"• Premis: {html.escape(premise)}",
        parse_mode="HTML",
    )


@require_member
async def looking_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    note = " ".join(context.args).strip() or "Terbuka untuk alur bebas / improvisasi."
    member = context.user_data["member"]
    await update.message.reply_text(
        f"<b>{settings.circle_name} • LOOKING FOR RP PARTNER</b>\n\n"
        f"• Member: <code>{member['member_code']}</code> (<b>{html.escape(member['display_name'])}</b>)\n"
        f"• Preferensi: {html.escape(note)}",
        parse_mode="HTML",
    )


@require_member
async def starter_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    s = random.choice(_STARTERS)
    await update.message.reply_text(
        f"<b>{settings.circle_name} • RP STARTER</b>\n\n<i>{html.escape(s)}</i>",
        parse_mode="HTML",
    )


@require_member
async def scene_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    sc = random.choice(_SCENE_SETTINGS)
    await update.message.reply_text(
        f"<b>{settings.circle_name} • SCENE SETTING</b>\n\n{html.escape(sc)}",
        parse_mode="HTML",
    )


@require_member
async def relationship_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    raw = " ".join(context.args).strip()
    if "|" not in raw:
        await update.message.reply_text(
            "Format: <code>/relationship Karakter A & Karakter B | Status Dinamika</code>",
            parse_mode="HTML",
        )
        return

    pair, status_rel = [p.strip() for p in raw.split("|", 1)]
    await update.message.reply_text(
        f"<b>{settings.circle_name} • CHARACTER DYNAMIC</b>\n\n"
        f"• Karakter: <b>{html.escape(pair)}</b>\n"
        f"• Dinamika: {html.escape(status_rel)}",
        parse_mode="HTML",
    )


@require_member
async def startscene_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    if chat_id in _ACTIVE_SCENES:
        await update.message.reply_text("Sesi perekaman RP sudah aktif di chat ini. Gunakan /endscene untuk mengakhiri.")
        return

    title = " ".join(context.args).strip() or "Untitled RP Session"
    tz = ZoneInfo(settings.timezone)
    _ACTIVE_SCENES[chat_id] = {
        "title": title,
        "started_at": datetime.now(tz).strftime("%Y-%m-%d %H:%M"),
        "lines": [],
    }
    await update.message.reply_text(
        f"<b>{settings.circle_name} • SCENE RECORDER STARTED</b>\n\n"
        f"• Judul Sesi: <b>{html.escape(title)}</b>\n"
        "Seluruh balasan teks di chat ini akan direkam hingga perintah <code>/endscene</code> dijalankan.",
        parse_mode="HTML",
    )


@require_member
async def endscene_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return

    chat_id = update.effective_chat.id
    session = _ACTIVE_SCENES.pop(chat_id, None)
    if not session:
        await update.message.reply_text("Tidak ada sesi RP yang sedang direkam di chat ini.")
        return

    lines = session["lines"]
    if not lines:
        await update.message.reply_text("Sesi dihentikan, tetapi belum ada teks RP yang terekam.")
        return

    header = (
        f"{settings.circle_name} — RP TRANSCRIPT\n"
        f"Title: {session['title']}\n"
        f"Started: {session['started_at']} ({settings.timezone})\n"
        f"Total Turns: {len(lines)}\n\n"
    )
    content = header + "\n\n".join(lines)
    buf = io.BytesIO(content.encode("utf-8"))
    safe_name = "".join(c if c.isalnum() else "_" for c in session["title"])[:30] or "scene"
    buf.name = f"{safe_name}_transcript.txt"

    await update.message.reply_document(
        document=buf,
        caption=(
            f"<b>{settings.circle_name} • SCENE ARCHIVED</b>\n"
            f"Judul: <b>{html.escape(session['title'])}</b> ({len(lines)} balasan)"
        ),
        parse_mode="HTML",
    )


@require_member
async def archive_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return

    session = _ACTIVE_SCENES.get(update.effective_chat.id)
    if not session:
        await update.message.reply_text("Tidak ada sesi aktif. Mulai perekaman dengan <code>/startscene [Judul]</code>.", parse_mode="HTML")
        return

    await update.message.reply_text(
        f"Sesi <b>{html.escape(session['title'])}</b> sedang berjalan ({len(session['lines'])} balasan terekam).",
        parse_mode="HTML",
    )


async def record_rp_scene_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat or not update.effective_user:
        return

    session = _ACTIVE_SCENES.get(update.effective_chat.id)
    if not session:
        return

    text = (update.message.text or update.message.caption or "").strip()
    if not text:
        return

    rec = await get_member_record(update.effective_user.id)
    sender_label = (
        f"[{rec['member_code']}] {rec['display_name']}"
        if rec
        else update.effective_user.full_name
    )
    session["lines"].append(f"{sender_label}:\n{text}")
