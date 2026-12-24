import hashlib
import html
import random
from datetime import datetime
from zoneinfo import ZoneInfo
from telegram import Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.utils.permissions import require_member, require_role, resolve_target_member

_DAILY_PROMPTS: list[str] = [
    "Satu prinsip hidup yang tidak pernah lu tawar dalam kondisi apa pun?",
    "Jika karakter lu harus mengkhianati satu orang demi bertahan hidup, siapa yang paling berisiko?",
    "Hal paling berbahaya dari seseorang yang terlalu pendiam di circle ini?",
    "Lebih memilih memegang kendali penuh dalam diam atau berada di garis depan dengan segala risiko?",
    "Satu rahasia kecil yang jarang diketahui orang lain tentang gaya komunikasi lu?",
    "Jika circle ini adalah sebuah organisasi rahasia, divisi apa yang paling cocok untuk lu?",
    "Keputusan tersulit apa yang pernah lu ambil tanpa menyesalinya sedikit pun?",
]

_QUESTIONS: list[str] = [
    "Apa kesan pertama lu saat pertama kali bergabung ke circle ini?",
    "Genre roleplay atau diskusi apa yang paling bikin lu betah berjam-jam?",
    "Siapa anggota di sini yang menurut lu paling misterius?",
    "Satu kebiasaan buruk yang diam-diam masih sering lu lakukan?",
    "Kalau bisa mengulang satu momen minggu ini, momen apa yang mau lu ubah?",
]

_TRUTHS: list[str] = [
    "Jujur: pernah pura-pura sibuk biar tidak membalas chat seseorang?",
    "Siapa member di circle ini yang paling sering bikin lu penasaran?",
    "Apa kebohongan paling halus yang pernah lu ucapkan minggu ini?",
    "Pernah baper dengan alur roleplay sendiri? Ceritakan singkat.",
    "Hal apa yang paling bikin lu langsung kehilangan respek pada seseorang?",
]

_DARES: list[str] = [
    "Ubah bio profil circle lu menggunakan /setbio dengan kalimat paling dramatis selama 2 jam.",
    "Kirim satu monolog karakter (minimal 3 kalimat) di grup utama sekarang.",
    "Tag satu member secara acak dan berikan pujian paling elegan versi lu.",
    "Gunakan gaya bahasa formal baku sepenuhnya selama 15 menit ke depan di grup.",
    "Kirim satu rekomendasi lagu yang paling menggambarkan suasana hati lu hari ini.",
]

_QUOTES: list[str] = [
    "Silence is not absence; it is precision waiting for the right moment.",
    "Loyalty is proven when nobody is watching and nothing is promised.",
    "Standards exist to separate noise from substance.",
    "Control your narrative before someone else writes it for you.",
    "A small circle with high trust outweighs a crowd built on convenience.",
]


@require_member
async def daily_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    tz = ZoneInfo(settings.timezone)
    day_index = datetime.now(tz).timetuple().tm_yday
    prompt_text = _DAILY_PROMPTS[day_index % len(_DAILY_PROMPTS)]
    await update.message.reply_text(
        f"<b>{settings.circle_name} • DAILY PROMPT</b>\n\n{html.escape(prompt_text)}",
        parse_mode="HTML",
    )


@require_member
async def question_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    q = random.choice(_QUESTIONS)
    await update.message.reply_text(
        f"<b>{settings.circle_name} • ICEBREAKER QUESTION</b>\n\n{html.escape(q)}",
        parse_mode="HTML",
    )


@require_member
async def truth_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    t = random.choice(_TRUTHS)
    await update.message.reply_text(
        f"<b>{settings.circle_name} • TRUTH</b>\n\n{html.escape(t)}",
        parse_mode="HTML",
    )


@require_member
async def dare_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    d = random.choice(_DARES)
    await update.message.reply_text(
        f"<b>{settings.circle_name} • DARE</b>\n\n{html.escape(d)}",
        parse_mode="HTML",
    )


@require_role("Moderator")
async def poll_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return

    raw = " ".join(context.args).strip()
    parts = [p.strip() for p in raw.split("|") if p.strip()]
    if len(parts) < 3 or len(parts) > 11:
        await update.message.reply_text(
            "Format: <code>/poll Pertanyaan | Opsi 1 | Opsi 2 | Opsi 3</code> (2–10 opsi)",
            parse_mode="HTML",
        )
        return

    question = parts[0][:255]
    options = [opt[:100] for opt in parts[1:]]
    await context.bot.send_poll(
        chat_id=update.effective_chat.id,
        question=question,
        options=options,
        is_anonymous=False,
    )


@require_member
async def vote_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    await update.message.reply_text(
        "Klik langsung salah satu pilihan pada polling aktif di grup untuk memberikan suara."
    )


@require_member
async def confess_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from bot.handlers.menfess import cmd
    await cmd(update,context)


@require_member
async def quote_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    q = random.choice(_QUOTES)
    await update.message.reply_text(
        f"<b>{settings.circle_name} • QUOTE</b>\n\n<i>“{html.escape(q)}”</i>",
        parse_mode="HTML",
    )


@require_member
async def ship_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    if len(context.args) < 2:
        await update.message.reply_text("Format: <code>/ship [Nama 1] [Nama 2]</code>", parse_mode="HTML")
        return

    name_a = context.args[0].strip()
    name_b = " ".join(context.args[1:]).strip()
    pair_key = "|".join(sorted([name_a.lower(), name_b.lower()]))
    digest = hashlib.sha256(pair_key.encode("utf-8")).hexdigest()
    score = int(digest[:4], 16) % 101

    filled = round(score / 10)
    bar = "█" * filled + "░" * (10 - filled)
    await update.message.reply_text(
        f"<b>{settings.circle_name} • COMPATIBILITY INDEX</b>\n\n"
        f"• Pair: <b>{html.escape(name_a)}</b> × <b>{html.escape(name_b)}</b>\n"
        f"• Chemistry: <code>[{bar}]</code> <b>{score}%</b>\n\n<i>Game hiburan, bukan penilaian hubungan sebenarnya.</i>",
        parse_mode="HTML",
    )


@require_member
async def roast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    target = await resolve_target_member(update, context.args)
    target_name = target["display_name"] if target else (" ".join(context.args).strip() or "Lu")
    roasts = [
        f"{target_name} mengetik seolah sedang menyusun strategi rahasia, padahal ujung-ujungnya cuma kirim stiker.",
        f"Aura {target_name} misterius sekali—saking misteriusnya, bahkan dirinya sendiri lupa tujuan masuk ke chat.",
        f"{target_name} punya standar tinggi, sayang kuota internet dan jam tidurnya tidak ikut standar itu.",
    ]
    await update.message.reply_text(
        f"<b>{settings.circle_name} • LIGHT ROAST</b>\n\n{html.escape(random.choice(roasts))}\n\n<i>Hanya candaan; lewati jika tidak nyaman.</i>",
        parse_mode="HTML",
    )


# The rank and top share one eligibility and tie-break policy. Membership is
# the population; message_count is historical observed activity, not a score.
_RANKED_MEMBERS = """
WITH ranked AS (
    SELECT u.id, u.member_code, u.display_name,
           COALESCE(u.message_count,0) AS message_count,
           ROW_NUMBER() OVER (ORDER BY COALESCE(u.message_count,0) DESC, u.id ASC) AS position,
           COUNT(*) OVER () AS total
    FROM users u JOIN memberships m ON m.user_id=u.id
    WHERE m.status='Active'
)
"""
_ACTIVITY_NOTE = "Total pesan grup yang tercatat oleh bot, bukan ukuran kualitas atau keaktifan hari ini."


@require_member
async def rank_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    requested = bool(context.args or getattr(update.message,"reply_to_message",None))
    target = (await resolve_target_member(update, context.args)) if requested else context.user_data["member"]
    if not target:
        await update.message.reply_text("Anggota tidak ditemukan. Gunakan /rank @username atau ID member.")
        return
    async with db.POOL.acquire() as conn:
        row = await conn.fetchrow(
            _RANKED_MEMBERS+" SELECT * FROM ranked WHERE id=$1", target["id"]
        )
    if not row:
        await update.message.reply_text("Anggota tersebut tidak termasuk anggota aktif Ruthless.")
        return

    await update.message.reply_text(
        f"<b>{html.escape(settings.circle_name)} • AKTIVITAS TERCATAT</b>\n\n"
        f"• Member: <code>{html.escape(str(row['member_code']))}</code> (<b>{html.escape(row['display_name'])}</b>)\n"
        f"• Peringkat: <b>#{row['position']} dari {row['total']}</b> anggota aktif\n"
        f"• Total pesan: <b>{row['message_count']:,}</b>\n\n"
        f"<i>{_ACTIVITY_NOTE}</i>",
        parse_mode="HTML",
    )


@require_member
async def top_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(_RANKED_MEMBERS+" SELECT * FROM ranked ORDER BY position LIMIT 10")

    if not rows:
        await update.message.reply_text("Belum ada anggota aktif yang terdaftar.")
        return

    lines = [f"<b>{html.escape(settings.circle_name)} • TOP PESAN TERCATAT ({len(rows)})</b>\n"]
    for r in rows:
        lines.append(
            f"<b>#{r['position']}</b> <code>{html.escape(str(r['member_code']))}</code> {html.escape(r['display_name'])} — "
            f"<b>{r['message_count']:,}</b> pesan"
        )
    lines.append(f"\n<i>{_ACTIVITY_NOTE}</i>")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")
