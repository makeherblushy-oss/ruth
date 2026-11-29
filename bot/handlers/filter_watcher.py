import html
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from telegram import ChatPermissions, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.dashboard import get_dynamic_setting
from bot.utils.permissions import get_member_record, is_owner, log_moderation_action

_FLOOD_BUCKETS: dict[int, deque[float]] = defaultdict(deque)
_LINK_REGEX = re.compile(r"(https?://|t\.me/|telegram\.me/|www\.)", re.IGNORECASE)


async def monitor_group_messages(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Watcher otomatis: menghitung aktivitas pesan, anti-flood, anti-link, dan filter kata terlarang."""
    if not update.message or not update.effective_user or not update.effective_chat:
        return
    if db.POOL is None:
        return

    tg_user = update.effective_user
    if tg_user.is_bot:
        return

    text_content = (update.message.text or update.message.caption or "").strip()
    if not text_content:
        return

    record = await get_member_record(tg_user.id)
    if record:
        async with db.POOL.acquire() as conn:
            await conn.execute(
                "UPDATE users SET message_count = message_count + 1, last_active = NOW() WHERE id = $1",
                record["id"],
            )

    # Jajaran Staff & OWNER_ID dikecualikan dari sanksi otomatis
    if is_owner(tg_user.id) or (record and (record["hierarchy_level"] or 6) <= 5):
        return

    # 1. Anti-Flood Guard
    now_mono = time.monotonic()
    bucket = _FLOOD_BUCKETS[tg_user.id]
    bucket.append(now_mono)
    while bucket and (now_mono - bucket[0]) > settings.anti_flood_window_sec:
        bucket.popleft()

    if len(bucket) > settings.anti_flood_limit:
        bucket.clear()
        try:
            await update.message.delete()
            until = datetime.now(timezone.utc) + timedelta(minutes=5)
            await context.bot.restrict_chat_member(
                chat_id=update.effective_chat.id,
                user_id=tg_user.id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=until,
            )
            await update.effective_chat.send_message(
                f"<b>{settings.circle_name} • ANTI-FLOOD</b>\n"
                f"{tg_user.mention_html()} dibatasi 5 menit karena spam beruntun.",
                parse_mode="HTML",
            )
        except Exception:
            pass
        return

    async with db.POOL.acquire() as conn:
        exempt = await conn.fetchval(
            "SELECT 1 FROM filter_exemptions WHERE chat_id = $1",
            update.effective_chat.id,
        )
        if exempt:
            return

        filter_on = (await get_dynamic_setting(conn, "filter_enabled")) == "on"
        anti_link_on = (await get_dynamic_setting(conn, "anti_link")) == "on"
        auto_delete_on = (await get_dynamic_setting(conn, "filter_auto_delete")) == "on"
        min_level = int(await get_dynamic_setting(conn, "filter_min_level") or "1")

        # 2. Anti-Link Guard
        if anti_link_on and _LINK_REGEX.search(text_content):
            if auto_delete_on:
                try:
                    await update.message.delete()
                except Exception:
                    pass
            await update.effective_chat.send_message(
                f"<b>{settings.circle_name} • ANTI-LINK</b>\n"
                f"{tg_user.mention_html()}, pengiriman tautan eksternal tidak diizinkan.",
                parse_mode="HTML",
            )
            return

        if not filter_on:
            return

        # 3. Forbidden Words Detection
        words_rows = await conn.fetch(
            "SELECT word, severity_level FROM forbidden_words WHERE severity_level >= $1",
            min_level,
        )

    lowered = text_content.lower()
    matched_word = None
    matched_level = 0
    for row in words_rows:
        pattern = rf"\b{re.escape(row['word'])}\b"
        if re.search(pattern, lowered):
            if row["severity_level"] > matched_level:
                matched_word = row["word"]
                matched_level = row["severity_level"]

    if not matched_word:
        return

    if matched_level >= 2 and auto_delete_on:
        try:
            await update.message.delete()
        except Exception:
            pass

    if matched_level >= 2 and record:
        async with db.POOL.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO warnings (user_id, issued_by, category, level, reason)
                VALUES ($1, $2, 'Auto-Filter', $3, $4)
                """,
                record["id"],
                settings.owner_id,
                matched_level,
                f"Kata terlarang terdeteksi (Level {matched_level})",
            )

    if matched_level == 4:
        until = datetime.now(timezone.utc) + timedelta(minutes=settings.default_mute_minutes)
        try:
            await context.bot.restrict_chat_member(
                chat_id=update.effective_chat.id,
                user_id=tg_user.id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=until,
            )
        except Exception:
            pass

    if matched_level >= 3:
        await log_moderation_action(
            context,
            tg_user,
            f"FILTER_LVL_{matched_level}",
            target_tg_id=tg_user.id,
            details=f"Kata terdeteksi: '{html.escape(matched_word)}'",
        )

    await update.effective_chat.send_message(
        f"<b>{settings.circle_name} • CONTENT FILTER (LEVEL {matched_level})</b>\n"
        f"{tg_user.mention_html()}, pesan melanggar standar bahasa circle.",
        parse_mode="HTML",
    )
