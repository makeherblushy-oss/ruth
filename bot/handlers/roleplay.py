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

    if not char_name or len(char_name) > 64:
        await update.message.reply_text("Nama karakter maksimal 64 karakter.")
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
    if not face_name or len(face_name) > 64:
        await update.message.reply_text("Format: <code>/claim [Nama Visual / Face Claim]</code>", parse_mode="HTML")
        return

    member = context.user_data["member"]
    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(lower($1),0))",face_name)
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
async def startscene_cmd(update,context):
    if not update.message or not update.effective_chat or update.effective_chat.type not in ("group","supergroup"):
        if update.message: await update.message.reply_text("Scene dimulai di grup RP yang disetujui.")
        return
    chat_id=update.effective_chat.id
    title=(" ".join(context.args).strip() or "Untitled scene")[:128]
    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1::bigint)",chat_id)
            active=await conn.fetchval("SELECT id FROM rp_scenes WHERE chat_id=$1 AND status='ACTIVE' ORDER BY id DESC LIMIT 1",chat_id)
            if active:
                await update.message.reply_text("Scene sudah aktif. /joinscene untuk ikut.");return
            sid=await conn.fetchval("""INSERT INTO rp_scenes(chat_id,title,started_by,status,transcript)
                VALUES($1,$2,$3,'ACTIVE','') RETURNING id""",chat_id,title,update.effective_user.id)
            await conn.execute("INSERT INTO rp_scene_participants(scene_id,telegram_id) VALUES($1,$2)",sid,update.effective_user.id)
    await update.message.reply_text(f"Scene · {title}\nHanya pesan peserta yang ikut direkam. /joinscene untuk setuju ikut; /leavescene untuk berhenti merekam. Transcript dikirim di grup ini saat host mengakhiri /endscene.")

@require_member
async def joinscene_cmd(update,context):
    if not update.message or update.effective_chat.type not in ("group","supergroup"):return
    async with db.POOL.acquire() as conn:
        sid=await conn.fetchval("SELECT id FROM rp_scenes WHERE chat_id=$1 AND status='ACTIVE' ORDER BY id DESC LIMIT 1",update.effective_chat.id)
        if not sid:await update.message.reply_text("Belum ada scene aktif.");return
        await conn.execute("""INSERT INTO rp_scene_participants(scene_id,telegram_id,active) VALUES($1,$2,true)
            ON CONFLICT(scene_id,telegram_id) DO UPDATE SET active=true""",sid,update.effective_user.id)
    await update.message.reply_text("Kamu ikut scene. Pesan berikut direkam dan transcript dibagikan ke grup ini. /leavescene untuk berhenti.")

@require_member
async def leavescene_cmd(update,context):
    if not update.message or update.effective_chat.type not in ("group","supergroup"):return
    async with db.POOL.acquire() as conn:
        await conn.execute("""UPDATE rp_scene_participants p SET active=false FROM rp_scenes s
            WHERE p.scene_id=s.id AND s.chat_id=$1 AND s.status='ACTIVE' AND p.telegram_id=$2""",update.effective_chat.id,update.effective_user.id)
    await update.message.reply_text("Pesan berikutnya tidak direkam.")

@require_member
async def endscene_cmd(update,context):
    if not update.message or update.effective_chat.type not in ("group","supergroup"):return
    chat_id=update.effective_chat.id
    async with db.POOL.acquire() as conn:
        session=await conn.fetchrow("SELECT * FROM rp_scenes WHERE chat_id=$1 AND status IN ('ACTIVE','READY') ORDER BY id DESC LIMIT 1",chat_id)
        if not session:await update.message.reply_text("Tidak ada scene aktif.");return
        rec=context.user_data["member"]
        if session["started_by"]!=update.effective_user.id and (rec["hierarchy_level"] or 6)>4:
            await update.message.reply_text("Hanya host atau admin yang bisa mengakhiri scene.");return
        await conn.execute("UPDATE rp_scenes SET status='READY',ended_at=NOW() WHERE id=$1",session["id"])
    if session["transcript"]:
        buf=io.BytesIO(session["transcript"].encode());buf.name=f"scene_{session['id']}.txt"
        try:await update.message.reply_document(buf,caption=f"Scene {session['title']}")
        except Exception:
            await update.message.reply_text("Ekspor belum terkirim. Data tetap tersimpan, ulangi /endscene.");return
    else:await update.message.reply_text("Scene berakhir tanpa pesan terekam.")
    async with db.POOL.acquire() as conn:
        await conn.execute("UPDATE rp_scenes SET status='CLOSED',transcript='' WHERE id=$1",session["id"])

@require_member
async def archive_cmd(update,context):
    if not update.message:return
    async with db.POOL.acquire() as conn:
        row=await conn.fetchrow("SELECT title,status FROM rp_scenes WHERE chat_id=$1 AND status IN ('ACTIVE','READY') ORDER BY id DESC LIMIT 1",update.effective_chat.id)
    await update.message.reply_text(f"Scene: {row['title']} · {row['status']}" if row else "Tidak ada scene aktif.")

async def record_rp_scene_message(update,context):
    if not update.message or not update.effective_user or not update.effective_chat or update.effective_chat.type not in ("group","supergroup") or db.POOL is None:return
    body=(update.message.text or update.message.caption or "").strip()
    if not body or update.effective_user.is_bot:return
    rec=await get_member_record(update.effective_user.id)
    if not rec or rec["status"]!="Active":return
    line=f"{rec['member_code']} · {rec['display_name']}: {body[:2000]}\n"
    async with db.POOL.acquire() as conn:
        await conn.execute("""UPDATE rp_scenes s SET transcript=LEFT(COALESCE(s.transcript,'') || $1,100000)
            FROM rp_scene_participants p WHERE p.scene_id=s.id AND s.status='ACTIVE'
            AND s.chat_id=$2 AND p.telegram_id=$3 AND p.active=true AND length(COALESCE(s.transcript,''))<100000""",
            line,update.effective_chat.id,update.effective_user.id)
