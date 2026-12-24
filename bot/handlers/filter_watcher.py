"""Group activity + filter enforcement. Automatic actions never mute members."""
import html
import logging
import re
import time
import unicodedata
from collections import defaultdict, deque
from telegram import Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.dashboard import get_dynamic_setting
from bot.utils.permissions import get_member_record, is_owner, log_moderation_action

log = logging.getLogger(__name__)
_FLOOD_BUCKETS: dict[tuple[int, int], deque[float]] = defaultdict(deque)
_FLOOD_NOTICE: dict[tuple[int, int], float] = {}
_LINK_REGEX = re.compile(r"(?:https?://|t\.me/|telegram\.me/|www\.)", re.IGNORECASE)
_MEDIA_FIELDS = ("photo", "sticker", "animation", "audio", "document", "voice",
                 "video", "video_note", "dice", "poll", "contact", "location",
                 "venue", "game", "paid_media", "story")


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


def match_forbidden(text: str, rows) -> tuple[str, int] | None:
    """Shared, literal whole-word/phrase matcher for Telegram and Unsent.

    Normalizing Unicode and whitespace catches fullwidth characters/phrases
    across line breaks without treating innocent substrings as a violation.
    """
    text = _normalize(text)
    if not text:
        return None
    found = []
    for row in rows:
        try:
            word = str(row["word"] or "")
            level = int(row["level"])
        except (TypeError, ValueError, KeyError):
            continue
        token = _normalize(word)
        if token and 1 <= level <= 4 and re.search(r"(?<!\w)" + re.escape(token) + r"(?!\w)", text):
            found.append((word, level))
    if found:
        return min(found, key=lambda item: (-item[1], _normalize(item[0]), item[0]))
    return None


def _on(value, default: bool) -> bool:
    if isinstance(value, str):
        if value.lower().strip() == "on":
            return True
        if value.lower().strip() == "off":
            return False
    return default


async def forbidden_match(conn, text: str) -> tuple[str, int] | None:
    if not text.strip() or not _on(await get_dynamic_setting(conn, "filter_enabled"), True):
        return None
    try:
        min_level = max(1, min(4, int(await get_dynamic_setting(conn, "filter_min_level"))))
    except (ValueError, TypeError):
        min_level = 1
    rows = await conn.fetch(
        "SELECT word, level FROM forbidden_words WHERE level >= $1", min_level
    )
    return match_forbidden(text, rows)


def has_link(message) -> bool:
    """Native entities cover hidden hyperlinks, plain text catches explicit links."""
    text = " ".join((getattr(message, "text", None) or "", getattr(message, "caption", None) or ""))
    if _LINK_REGEX.search(text):
        return True
    for entity in (*(getattr(message, "entities", ()) or ()), *(getattr(message, "caption_entities", ()) or ())):
        kind = getattr(entity, "type", None)
        if kind == "url":
            return True
        if kind == "text_link":
            url = (getattr(entity, "url", None) or "").lower()
            # Explicit member mentions, not external links.
            if not url.startswith("tg://user?"):
                return True
    return False


def _content_message(message) -> bool:
    # No service events (join/leave/pin/etc.), even when a global media route
    # delivers them; count text, captions, and user-created attachments.
    return bool(
        getattr(message, "text", None) is not None
        or getattr(message, "caption", None) is not None
        or any(getattr(message, attr, None) for attr in _MEDIA_FIELDS)
    )


def _clear_flood(key: tuple[int, int]) -> None:
    _FLOOD_BUCKETS.pop(key, None)
    _FLOOD_NOTICE.pop(key, None)


def _flood(key: tuple[int, int], now: float) -> tuple[bool, bool]:
    """Return (over limit, public notice due), with bounded memory/cooldown."""
    window = settings.anti_flood_window_sec
    limit = settings.anti_flood_limit
    if window <= 0 or limit <= 0:
        _clear_flood(key)
        return False, False
    if len(_FLOOD_BUCKETS) >= 2000:
        for old_key, bucket in list(_FLOOD_BUCKETS.items()):
            if not bucket or now - bucket[-1] > window:
                _clear_flood(old_key)
        if len(_FLOOD_BUCKETS) >= 2000 and key not in _FLOOD_BUCKETS:
            oldest = min(_FLOOD_BUCKETS, key=lambda item: _FLOOD_BUCKETS[item][-1])
            _clear_flood(oldest)
    bucket = _FLOOD_BUCKETS[key]
    while bucket and now - bucket[0] > window:
        bucket.popleft()
    bucket.append(now)
    # Keep only enough timestamps to distinguish threshold crossing.
    while len(bucket) > limit + 1:
        bucket.popleft()
    exceeded = len(bucket) > limit
    notice = exceeded and now - _FLOOD_NOTICE.get(key, float("-inf")) >= window
    if notice:
        _FLOOD_NOTICE[key] = now
    return exceeded, notice


async def _delete(message, enabled: bool) -> str:
    if not enabled:
        return "off"
    try:
        return "ok" if await message.delete() is True else "failed"
    except Exception:
        return "failed"


async def _record_violation(chat_id, user_id, word, action, record=None, level=0):
    """Record the actual deletion + warning result, never the intended action."""
    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            warn = "n/a"
            if level >= 2:
                if record is None:
                    warn = "unknown member"
                else:
                    await conn.execute(
                        """INSERT INTO warnings (user_id,chat_id,issued_by,category,level,reason)
                           VALUES ($1,$2,$3,'Auto-Filter',$4,$5)""",
                        record["id"], chat_id, settings.owner_id, level,
                        f"Kata terlarang terdeteksi (Level {level})",
                    )
                    warn = "ok"
            details = f"{action}; warn={warn}"
            await conn.execute(
                """INSERT INTO filter_logs(chat_id,user_id,word,action_taken)
                   VALUES($1,$2,$3,$4)""",
                chat_id, user_id, word[:128], details[:64],
            )
            return details


async def _notify_staff(context, user, action, details):
    try:
        await log_moderation_action(context, user, action, user.id, details)
    except Exception:
        log.warning("Gagal mengirim audit filter %s", action)


async def _notice(chat, text):
    try:
        await chat.send_message(text, parse_mode="HTML")
    except Exception:
        log.warning("Gagal mengirim peringatan filter ke grup")


async def monitor_group_messages(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scope to circle groups; count media-only activity; obey all exemptions."""
    message, user, chat = update.message, update.effective_user, update.effective_chat
    if not message or not user or not chat or db.POOL is None or user.is_bot:
        return
    # Telegram group guard also runs upstream. Keep this handler safe when
    # called on its own, and don't count the separate staff log group.
    valid_chats = set(settings.allowed_group_ids) | {settings.main_group_id}
    if chat.type not in {"group", "supergroup"} or chat.id not in valid_chats:
        return
    if chat.id == settings.log_group_id and chat.id != settings.main_group_id:
        return
    if not _content_message(message):
        return
    text = (getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
    key = (chat.id, user.id)
    record = await get_member_record(user.id)
    async with db.POOL.acquire() as conn:
        if record:
            await conn.execute(
                """UPDATE users SET message_count=COALESCE(message_count,0)+1,
                   last_active=NOW(),username=$2 WHERE id=$1""",
                record["id"], getattr(user, "username", None),
            )

        # Staff and configured exemptions bypass all automated enforcement,
        # not only the word matcher. Activity remains counted.
        if is_owner(user.id) or (
            record and record["status"] == "Active" and (record["hierarchy_level"] or 6) <= 5
        ):
            _clear_flood(key)
            return
        exempt = await conn.fetchval(
            """SELECT 1 FROM filter_exemptions WHERE
               (target_type='chat' AND target_id=$1) OR
               (target_type='user' AND target_id=$2) LIMIT 1""",
            chat.id, user.id,
        )
        if exempt:
            _clear_flood(key)
            return

        flood_on = _on(await get_dynamic_setting(conn, "anti_flood"), True)
        anti_link_on = _on(await get_dynamic_setting(conn, "anti_link"), True)
        auto_delete = _on(await get_dynamic_setting(conn, "filter_auto_delete"), True)
        notify = _on(await get_dynamic_setting(conn, "filter_notify_admin"), True)
        if flood_on:
            flood, flood_notice = _flood(key, time.monotonic())
        else:
            _clear_flood(key)
            flood, flood_notice = False, False

        linked = anti_link_on and has_link(message)
        # One action per message, in the same order as before, no double delete.
        match = await forbidden_match(conn, text) if not flood and not linked else None

    if flood:
        deletion = await _delete(message, auto_delete)
        details = await _record_violation(chat.id, user.id, "Anti-flood", f"flood; delete={deletion}")
        if flood_notice:
            await _notice(chat, f"{user.mention_html()} · jangan spam. Staff dapat meninjau.")
            if notify:
                await _notify_staff(context, user, "FILTER_FLOOD_REVIEW", f"Anti-flood; {details}. Mute manual oleh operator/owner.")
        return

    if linked:
        deletion = await _delete(message, auto_delete)
        details = await _record_violation(chat.id, user.id, "Anti-link", f"link; delete={deletion}")
        if notify:
            await _notify_staff(context, user, "FILTER_LINK_REVIEW", f"Tautan eksternal; {details}.")
        await _notice(
            chat, f"<b>{html.escape(settings.circle_name)} • ANTI-LINK</b>\n"
            f"{user.mention_html()}, pengiriman tautan eksternal tidak diizinkan."
        )
        return

    if not match:
        return

    word, level = match
    deletion = await _delete(message, auto_delete and level >= 2) if level >= 2 else "n/a"
    details = await _record_violation(chat.id,user.id,word,f"word L{level}; delete={deletion}",record,level)
    if level >= 3 and notify:
        await _notify_staff(context,user,f"FILTER_LVL_{level}",f"Kata terdeteksi: {word[:128]}; {details}.")
    await _notice(
        chat,
        f"<b>{html.escape(settings.circle_name)} • CONTENT FILTER (LEVEL {level})</b>\n"
        f"{user.mention_html()}, pesan melanggar standar bahasa circle.",
    )
