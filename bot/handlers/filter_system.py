import html
import secrets
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from telegram import Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.dashboard import get_dynamic_setting, set_dynamic_setting
from bot.handlers.filter_watcher import monitor_group_messages  # noqa: F401
from bot.utils.permissions import log_moderation_action, require_role

LEVEL_LABELS: dict[int, str] = {
    1: "Mild (Teguran)",
    2: "Moderate (Warn; hapus jika aktif)",
    3: "Severe (Warn + Log; hapus jika aktif)",
    4: "Critical (Warn + Review; hapus jika aktif)",
}


WORD_PAGE_SIZE = 20
LOG_PAGE_SIZE = 12
_RESET_TTL = 90


def _private(update) -> bool:
    return bool(update.effective_chat and update.effective_chat.type == "private")


def _requested_page(args) -> int | None:
    if not args:
        return 1
    if len(args) != 1 or not args[0].isascii() or not args[0].isdigit() or len(args[0]) > 9:
        return None
    value = int(args[0])
    return value if value >= 1 else None


def _clip_units(value, limit) -> str:
    """Bound visible UTF-16 units while preserving complete Python characters."""
    value = " ".join(str(value or "-").split())
    out = []
    units = 0
    for char in value:
        char_units = 2 if ord(char) > 0xffff else 1
        if units + char_units > limit:
            return "".join(out[:-1] if units >= limit else out) + "…"
        units += char_units
        out.append(char)
    return "".join(out)


def _local_date(value) -> str:
    if not isinstance(value, datetime):
        return "-"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo(settings.timezone)).strftime("%d/%m %H:%M")


async def render_wordlist_page(conn, page: int) -> tuple[str, int, int]:
    total = await conn.fetchval("SELECT COUNT(*) FROM forbidden_words")
    pages = max(1, (total + WORD_PAGE_SIZE - 1) // WORD_PAGE_SIZE)
    page = min(max(1, page), pages)
    rows = await conn.fetch(
        """SELECT word, level FROM forbidden_words ORDER BY level DESC, word ASC, id ASC
           LIMIT $1 OFFSET $2""",
        WORD_PAGE_SIZE, (page - 1) * WORD_PAGE_SIZE,
    )
    if not rows:
        return "Daftar kata terlarang masih kosong.", page, pages

    lines = [f"<b>{html.escape(settings.circle_name)} • DAFTAR FILTER ({total})</b>",
             f"Halaman {page}/{pages} · Level 4 adalah tertinggi.\n"]
    truncated = False
    for r in rows:
        word = str(r["word"])
        preview = _clip_units(word, 128)
        truncated |= preview != word
        lines.append(f"• L{r['level']} · <code>{html.escape(preview)}</code>")
    if truncated:
        lines.append("Kata panjang diringkas pada daftar.")
    lines.append(f"\n<i>Halaman lain: /wordlist [1–{pages}]</i>")
    return "\n".join(lines), page, pages


def _filter_outcome(raw) -> str:
    raw = str(raw or "")
    parts = raw.split("; ")
    # Legacy rows only stored the severity rather than the actual result.
    if not parts or len(parts) == 1:
        return f"{raw or 'Filter'} · hasil hapus belum tercatat"
    label = parts[0].replace("word L", "Kata · L").replace("flood", "Flood").replace("link", "Link")
    detail = dict(part.split("=", 1) for part in parts[1:] if "=" in part)
    deletion = {"ok": "dihapus", "failed": "gagal hapus", "off": "auto-delete nonaktif",
                "n/a": "teguran saja"}.get(detail.get("delete"), "hapus belum pasti")
    warning = {"ok": "warning tercatat", "unknown member": "warning tidak dicatat (belum terdaftar)"}.get(detail.get("warn"), "")
    return f"{label} · {deletion}" + (f" · {warning}" if warning else "")


async def render_filterlog_page(conn, page: int) -> tuple[str, int, int]:
    total = await conn.fetchval("SELECT COUNT(*) FROM filter_logs")
    pages = max(1, (total + LOG_PAGE_SIZE - 1) // LOG_PAGE_SIZE)
    page = min(max(1, page), pages)
    rows = await conn.fetch(
        """SELECT chat_id,user_id,word,action_taken,created_at FROM filter_logs
           ORDER BY created_at DESC, id DESC LIMIT $1 OFFSET $2""",
        LOG_PAGE_SIZE, (page - 1) * LOG_PAGE_SIZE,
    )
    if not rows:
        return "Belum ada log pelanggaran filter.", page, pages

    lines = [f"<b>{html.escape(settings.circle_name)} • LOG FILTER ({total})</b>",
             f"Halaman {page}/{pages} · Waktu {html.escape(settings.timezone)}\n"]
    for r in rows:
        ts = _local_date(r["created_at"])
        word = html.escape(_clip_units(r["word"], 90))
        detail = html.escape(_clip_units(_filter_outcome(r["action_taken"]), 130))
        target = html.escape(str(r["user_id"] or "-"))
        lines.append(f"• {ts} · <code>{target}</code>\n{word} / {detail}")
    lines.append(f"\n<i>Halaman lain: /filterlogs [1–{pages}]</i>")
    return "\n".join(lines), page, pages


@require_role("Administrator")
async def filter_toggle_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    arg = context.args[0].lower().strip() if context.args else ""
    if arg not in ("on", "off"):
        await update.message.reply_text("Format: <code>/filter [on|off]</code>", parse_mode="HTML")
        return

    async with db.POOL.acquire() as conn:
        await set_dynamic_setting(conn, "filter_enabled", arg)

    await update.message.reply_text(
        f"Filter kata terlarang diatur ke <b>{arg.upper()}</b>.",
        parse_mode="HTML",
    )


@require_role("Moderator")
async def filterstatus_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        enabled = await get_dynamic_setting(conn, "filter_enabled")
        min_lvl = await get_dynamic_setting(conn, "filter_min_level")
        anti_link = await get_dynamic_setting(conn, "anti_link")
        anti_flood = await get_dynamic_setting(conn, "anti_flood") or "on"
        auto_del = await get_dynamic_setting(conn, "filter_auto_delete")
        total_words = await conn.fetchval("SELECT COUNT(*) FROM forbidden_words")

    await update.message.reply_text(
        f"<b>{settings.circle_name} • FILTER STATUS</b>\n\n"
        f"• Status Filter: <b>{enabled.upper()}</b>\n"
        f"• Anti-Link Guard: <b>{anti_link.upper()}</b>\n"
        f"• Anti-Flood Guard: <b>{anti_flood.upper()}</b>\n"
        f"• Auto-Delete: <b>{auto_del.upper()}</b>\n"
        f"• Sensitivitas Minimum: <b>Level {min_lvl}</b>\n"
        f"• Total Kata Terlarang: <b>{total_words}</b>",
        parse_mode="HTML",
    )


@require_role("Moderator")
async def badwords_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await wordlist_cmd(update, context)


@require_role("Administrator")
async def addword_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    if not context.args:
        await update.message.reply_text(
            "Format: <code>/addword [kata] [level 1-4]</code>\nContoh: <code>/addword toxic 2</code>",
            parse_mode="HTML",
        )
        return

    args = list(context.args)
    level = 2
    if len(args) >= 2 and args[-1].isdigit():
        if args[-1] not in ("1","2","3","4"):
            await update.message.reply_text("Level harus 1–4.")
            return
        level = int(args.pop())
    word = " ".join(args).casefold().strip()
    if not word or len(word)>128:
        await update.message.reply_text("Panjang kata/frasa maksimal 128 karakter.");return

    async with db.POOL.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO forbidden_words (word, level, added_by)
            VALUES ($1, $2, $3)
            ON CONFLICT (word) DO UPDATE SET level = EXCLUDED.level
            """,
            word,
            level,
            update.effective_user.id,
        )

    await log_moderation_action(
        context,
        update.effective_user,
        "FILTER_WORD_ADDED",
        details=f"'{word}' (Level {level})",
    )
    await update.message.reply_text(
        f"Kata <code>{html.escape(word)}</code> ditambahkan pada <b>Level {level}</b> ({LEVEL_LABELS[level]}).",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def importwords_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    raw = " ".join(context.args).strip()
    if not raw:
        await update.message.reply_text(
            "Format: <code>/importwords kata1, kata2, kata3</code>",
            parse_mode="HTML",
        )
        return

    items = [w.strip().lower() for w in raw.split(",") if w.strip()]
    added = 0
    async with db.POOL.acquire() as conn:
        for w in items[:100]:
            if len(w)>128:continue
            result=await conn.execute(
                "INSERT INTO forbidden_words(word,level,added_by) VALUES($1,2,$2) ON CONFLICT(word) DO NOTHING",
                w,update.effective_user.id)
            if result!="INSERT 0 0":added+=1

    await update.message.reply_text(f"Berhasil memproses <b>{added}</b> kata terlarang ke database.", parse_mode="HTML")


@require_role("Administrator")
async def delword_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    if not context.args:
        await update.message.reply_text("Format: <code>/delword [kata]</code>", parse_mode="HTML")
        return

    word = " ".join(context.args).casefold().strip()
    async with db.POOL.acquire() as conn:
        res = await conn.execute("DELETE FROM forbidden_words WHERE word = $1", word)

    if res == "DELETE 0":
        await update.message.reply_text(f"Kata <code>{html.escape(word)}</code> tidak ditemukan.", parse_mode="HTML")
        return

    await update.message.reply_text(f"Kata <code>{html.escape(word)}</code> dihapus dari daftar filter.", parse_mode="HTML")


@require_role("Moderator")
async def wordlist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return
    if not _private(update):
        await update.message.reply_text("Daftar filter khusus staff. Buka PM bot: /wordlist")
        return
    page = _requested_page(context.args)
    if page is None:
        await update.message.reply_text("Format: /wordlist [halaman]")
        return
    async with db.POOL.acquire() as conn:
        text, _, _ = await render_wordlist_page(conn, page)
    await update.message.reply_text(text, parse_mode="HTML")


@require_role("Administrator")
async def filterlevel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    if not context.args or context.args[0] not in ("1", "2", "3", "4"):
        await update.message.reply_text("Format: <code>/filterlevel [1|2|3|4]</code>", parse_mode="HTML")
        return

    lvl = context.args[0]
    async with db.POOL.acquire() as conn:
        await set_dynamic_setting(conn, "filter_min_level", lvl)

    await update.message.reply_text(f"Sensitivitas filter diatur ke <b>Level {lvl}</b>.", parse_mode="HTML")


@require_role("Administrator")
async def filteraction_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    arg = context.args[0].lower().strip() if context.args else ""
    if arg not in ("on", "off"):
        await update.message.reply_text("Format auto-delete pelanggaran: <code>/filteraction [on|off]</code>", parse_mode="HTML")
        return

    async with db.POOL.acquire() as conn:
        await set_dynamic_setting(conn, "filter_auto_delete", arg)

    await update.message.reply_text(f"Auto-delete pelanggaran diatur ke <b>{arg.upper()}</b>.", parse_mode="HTML")


@require_role("Administrator")
async def filterexempt_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat or db.POOL is None:
        return

    chat_id = update.effective_chat.id
    if (update.effective_chat.type not in ("group", "supergroup")
            or chat_id not in (set(settings.allowed_group_ids) | {settings.main_group_id})
            or (chat_id == settings.log_group_id and chat_id != settings.main_group_id)):
        await update.message.reply_text("Gunakan /filterexempt di grup circle yang ingin dikecualikan.")
        return
    async with db.POOL.acquire() as conn:
        exists = await conn.fetchval("SELECT 1 FROM filter_exemptions WHERE target_type = 'chat' AND target_id = $1", chat_id)
        if exists:
            await conn.execute("DELETE FROM filter_exemptions WHERE target_type = 'chat' AND target_id = $1", chat_id)
            await update.message.reply_text("Pengecualian grup dicabut. Filter kata, anti-link, dan anti-flood kembali mengikuti pengaturan aktif.")
        else:
            await conn.execute("INSERT INTO filter_exemptions (target_type,target_id) VALUES ('chat',$1) ON CONFLICT(target_type,target_id) DO NOTHING", chat_id)
            await update.message.reply_text("Grup ini dikecualikan dari filter kata, anti-link, dan anti-flood.")


@require_role("Moderator")
async def filterlogs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return
    if not _private(update):
        await update.message.reply_text("Log filter khusus staff. Buka PM bot: /filterlogs")
        return
    page = _requested_page(context.args)
    if page is None:
        await update.message.reply_text("Format: /filterlogs [halaman]")
        return
    async with db.POOL.acquire() as conn:
        text, _, _ = await render_filterlog_page(conn, page)
    await update.message.reply_text(text, parse_mode="HTML")


@require_role("Head Administrator")
async def resetfilter_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return
    if not _private(update):
        await update.message.reply_text("Reset filter hanya bisa melalui PM bot.")
        return
    args = context.args or []
    state = context.user_data.get("filter_reset")
    if args and args[0].lower() == "cancel":
        context.user_data.pop("filter_reset", None)
        await update.message.reply_text("Reset daftar filter dibatalkan.")
        return
    if args and args[0].lower() == "confirm":
        if not (isinstance(state,dict) and len(args)==2
                and state.get("actor")==update.effective_user.id
                and state.get("expires", 0)>time.monotonic()
                and args[1].isascii() and len(args[1])==8
                and secrets.compare_digest(str(state.get("token", "")), args[1])):
            await update.message.reply_text("Konfirmasi tidak berlaku. Ketik /resetfilter untuk membuat konfirmasi baru.")
            return
        context.user_data.pop("filter_reset", None)
        # Only reset the exact rule set reviewed. Do not restart IDs or erase
        # historical filter logs/warnings.
        async with db.POOL.acquire() as conn:
            async with conn.transaction():
                await conn.execute("LOCK TABLE forbidden_words IN SHARE ROW EXCLUSIVE MODE")
                current = await conn.fetch("SELECT id,word,level FROM forbidden_words ORDER BY id")
                snapshot = [(r["id"],r["word"],r["level"]) for r in current]
                if snapshot != state["snapshot"]:
                    await update.message.reply_text("Daftar sudah berubah. Periksa ulang dengan /resetfilter.")
                    return
                result = await conn.execute("DELETE FROM forbidden_words")
        await log_moderation_action(context, update.effective_user, "FILTER_WORDLIST_RESET", details=result)
        await update.message.reply_text("Daftar kata terlarang dikosongkan. Log dan warning lama tetap aman.")
        return
    if args:
        await update.message.reply_text("Format: /resetfilter atau /resetfilter cancel")
        return
    async with db.POOL.acquire() as conn:
        rows = await conn.fetch("SELECT id,word,level FROM forbidden_words ORDER BY id")
    if not rows:
        await update.message.reply_text("Daftar kata terlarang sudah kosong.")
        return
    token = secrets.token_hex(4)
    context.user_data["filter_reset"] = {
        "actor": update.effective_user.id, "expires": time.monotonic()+_RESET_TTL,
        "token": token, "snapshot": [(r["id"],r["word"],r["level"]) for r in rows],
    }
    await update.message.reply_text(
        f"Reset akan menghapus {len(rows)} kata/frasa dari filter aktif. Log dan warning lama tidak dihapus.\n\n"
        f"Jika yakin, ketik /resetfilter confirm {token} dalam {_RESET_TTL} detik.\n"
        "Batal: /resetfilter cancel"
    )
