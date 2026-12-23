import html
from telegram import Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.dashboard import get_dynamic_setting, set_dynamic_setting
from bot.handlers.filter_watcher import monitor_group_messages  # noqa: F401
from bot.utils.permissions import log_moderation_action, require_role

LEVEL_LABELS: dict[int, str] = {
    1: "Mild (Teguran)",
    2: "Moderate (Hapus + Warn)",
    3: "Severe (Hapus + Warn + Log)",
    4: "Critical (Hapus + Warn + Review)",
}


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
        auto_del = await get_dynamic_setting(conn, "filter_auto_delete")
        total_words = await conn.fetchval("SELECT COUNT(*) FROM forbidden_words")

    await update.message.reply_text(
        f"<b>{settings.circle_name} • FILTER STATUS</b>\n\n"
        f"• Status Filter: <b>{enabled.upper()}</b>\n"
        f"• Anti-Link Guard: <b>{anti_link.upper()}</b>\n"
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

    word = context.args[0].lower().strip()
    if not word or len(word)>128:
        await update.message.reply_text("Panjang kata maksimal 128 karakter.");return
    level = 2
    if len(context.args) >= 2 and context.args[1].isdigit():
        level = min(4, max(1, int(context.args[1])))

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

    word = context.args[0].lower().strip()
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

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            "SELECT word, level FROM forbidden_words ORDER BY level DESC, word ASC LIMIT 60"
        )

    if not rows:
        await update.message.reply_text("Daftar kata terlarang masih kosong.")
        return

    grouped: dict[int, list[str]] = {4: [], 3: [], 2: [], 1: []}
    for r in rows:
        lvl = r["level"] if r["level"] in grouped else 2
        grouped[lvl].append(f"<code>{html.escape(r['word'])}</code>")

    lines = [f"<b>{settings.circle_name} • FORBIDDEN WORDLIST ({len(rows)})</b>\n"]
    for lvl in (4, 3, 2, 1):
        if grouped[lvl]:
            lines.append(f"<b>Level {lvl}:</b> {', '.join(grouped[lvl])}")

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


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
    async with db.POOL.acquire() as conn:
        exists = await conn.fetchval("SELECT 1 FROM filter_exemptions WHERE target_type = 'chat' AND target_id = $1", chat_id)
        if exists:
            await conn.execute("DELETE FROM filter_exemptions WHERE target_type = 'chat' AND target_id = $1", chat_id)
            await update.message.reply_text("Pengecualian filter pada grup ini dicabut.")
        else:
            await conn.execute("INSERT INTO filter_exemptions (target_type,target_id) VALUES ('chat',$1) ON CONFLICT(target_type,target_id) DO NOTHING", chat_id)
            await update.message.reply_text("Grup ini dikecualikan dari deteksi kata terlarang.")


@require_role("Moderator")
async def filterlogs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT action, target_id, details, created_at
            FROM moderation_logs
            WHERE action LIKE 'FILTER_%'
            ORDER BY created_at DESC
            LIMIT 10
            """
        )

    if not rows:
        await update.message.reply_text("Belum ada log pelanggaran filter.")
        return

    lines = [f"<b>{settings.circle_name} • FILTER VIOLATION LOGS</b>\n"]
    for r in rows:
        ts = r["created_at"].strftime("%d/%m %H:%M")
        lines.append(f"• [{ts}] <code>{r['target_id']}</code> — {html.escape((r['details'] or '-')[:65])}")

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


@require_role("Head Administrator")
async def resetfilter_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        await conn.execute("TRUNCATE TABLE forbidden_words RESTART IDENTITY")

    await log_moderation_action(context, update.effective_user, "FILTER_WORDLIST_RESET")
    await update.message.reply_text("Seluruh daftar kata terlarang berhasil dikosongkan.")
