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
    if not update.message or not update.effective_user:
        return

    confession = " ".join(context.args).strip()
    if not confession or len(confession) > 600:
        await update.message.reply_text(
            "Format: <code>/confess [Pesan Anonim Maks 600 Karakter]</code>",
            parse_mode="HTML",
        )
        return

    if update.effective_chat.type != "private":
        await update.message.reply_text("Confess hanya lewat PM. Staff dapat mengetahui identitas pengirim.")
        return

    member = context.user_data["member"]
    await context.bot.send_message(
        chat_id=settings.main_group_id,
        text=(
            f"<b>{settings.circle_name} • ANONYMOUS CONFESSION</b>\n\n"
            f"<i>“{html.escape(confession)}”</i>"
        ),
        parse_mode="HTML",
    )
    try:
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=(
                f"<b>{settings.circle_name} • CONFESS AUDIT</b>\n"
                f"Pengirim Asli: <code>{member['member_code']}</code> ({html.escape(member['display_name'])})"
            ),
            parse_mode="HTML",
        )
    except Exception:
        pass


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
        f"• Chemistry: <code>[{bar}]</code> <b>{score}%</b>",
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
        f"<b>{settings.circle_name} • LIGHT ROAST</b>\n\n{html.escape(random.choice(roasts))}",
        parse_mode="HTML",
    )


@require_member
async def rank_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    target = await resolve_target_member(update, context.args) or context.user_data["member"]
    async with db.POOL.acquire() as conn:
        pos = await conn.fetchval(
            "SELECT COUNT(*) + 1 FROM users WHERE message_count > $1",
            target["message_count"],
        )
        total = await conn.fetchval("SELECT COUNT(*) FROM users")

    await update.message.reply_text(
        f"<b>{settings.circle_name} • ACTIVITY RANK</b>\n\n"
        f"• Member: <code>{target['member_code']}</code> (<b>{html.escape(target['display_name'])}</b>)\n"
        f"• Peringkat: <b>#{pos} dari {total}</b>\n"
        f"• Total Pesan: <b>{target['message_count']:,}</b>",
        parse_mode="HTML",
    )


@require_member
async def top_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT member_code, display_name, message_count
            FROM users
            ORDER BY message_count DESC, id ASC
            LIMIT 10
            """
        )

    if not rows:
        await update.message.reply_text("Belum ada data peringkat.")
        return

    lines = [f"<b>{settings.circle_name} • TOP 10 ACTIVE MEMBERS</b>\n"]
    for idx, r in enumerate(rows, start=1):
        lines.append(
            f"<b>#{idx}</b> <code>{r['member_code']}</code> {html.escape(r['display_name'])} — "
            f"<b>{r['message_count']:,}</b> msgs"
        )

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")
