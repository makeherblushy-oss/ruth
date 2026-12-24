import functools
import html
import logging
from telegram import Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.lifecycle import refresh_member_access,registration_message

ROLE_LEVELS: dict[str, int] = {
    "Founder": 1,
    "Co-Founder": 2,
    "Head Administrator": 3,
    "Administrator": 4,
    "Moderator": 5,
    "Member": 6,
}


def is_owner(tg_user_id: int) -> bool:
    return tg_user_id == settings.owner_id


async def get_member_record(telegram_id: int):
    if db.POOL is None:
        return None
    async with db.POOL.acquire() as conn:
        return await conn.fetchrow(
            """
            SELECT
                u.id,
                u.telegram_id,
                u.member_code,
                u.username,
                u.display_name,
                u.bio,
                u.joined_at,
                u.message_count,
                r.name AS role_name,
                r.hierarchy_level,
                COALESCE(m.status, 'Inactive') AS status
            FROM users u
            LEFT JOIN roles r ON u.role_id = r.id
            LEFT JOIN memberships m ON m.user_id = u.id
            WHERE u.telegram_id = $1
            """,
            telegram_id,
        )


def require_member(func):
    @functools.wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        tg_user = update.effective_user
        if not tg_user:
            return
        record = await get_member_record(tg_user.id)
        if not record:
            if update.message:
                await update.message.reply_text(
                    "Identitas belum terdaftar. Ketik <code>/register</code> terlebih dahulu.",
                    parse_mode="HTML",
                )
            return
        recovery={"check_cmd","rules_cmd","complaint_cmd","status_cmd"}
        if func.__name__ not in recovery:
            record,reason,_=await refresh_member_access(context.bot,tg_user,record)
            if reason:
                if update.message:await update.message.reply_text(registration_message(reason))
                return
        context.user_data["member"] = dict(record)
        return await func(update, context, *args, **kwargs)

    return wrapper


def require_role(min_role: str):
    required_level = ROLE_LEVELS.get(min_role, 6)

    def decorator(func):
        @functools.wraps(func)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
            tg_user = update.effective_user
            if not tg_user:
                return
            record = await get_member_record(tg_user.id)
            if not record:
                if update.message:
                    await update.message.reply_text(
                        "Identitas belum terdaftar. Ketik <code>/register</code> terlebih dahulu.",
                        parse_mode="HTML",
                    )
                return

            record,reason,actual=await refresh_member_access(context.bot,tg_user,record)
            if reason or actual is None:
                if update.message:await update.message.reply_text(registration_message(reason or "unavailable"))
                return
            if not is_owner(tg_user.id) and (
                actual.status not in ("administrator","creator") or
                (record.get("role_name")=="Founder" and actual.status!="creator")
            ):
                if update.message:await update.message.reply_text("Hak staff Telegram tidak aktif.")
                return
            user_level = 1 if is_owner(tg_user.id) else (record["hierarchy_level"] or 6)
            if user_level > required_level:
                if update.message:
                    await update.message.reply_text(
                        f"Akses ditolak. Perintah ini membutuhkan jabatan minimal <b>{min_role}</b>.",
                        parse_mode="HTML",
                    )
                return

            context.user_data["member"] = dict(record)
            return await func(update, context, *args, **kwargs)

        return wrapper

    return decorator


async def resolve_target_member(update: Update, args: list[str] | None):
    if db.POOL is None:
        return None

    if update.message and update.message.reply_to_message and update.message.reply_to_message.from_user:
        return await get_member_record(update.message.reply_to_message.from_user.id)

    if not args:
        return None

    token = args[0].strip()
    async with db.POOL.acquire() as conn:
        if token.startswith("@"):
            uname = token[1:]
            candidates=await conn.fetch(
                """
                SELECT u.id, u.telegram_id, u.member_code, u.username, u.display_name, u.bio,
                       u.joined_at, u.message_count, r.name AS role_name, r.hierarchy_level,
                       COALESCE(m.status, 'Inactive') AS status
                FROM users u
                LEFT JOIN roles r ON u.role_id = r.id
                LEFT JOIN memberships m ON m.user_id = u.id
                WHERE LOWER(u.username) = LOWER($1)
                """,
                uname,
            )
            if len(candidates)!=1:return None
            candidate=candidates[0]
            try:
                actual=await update.get_bot().get_chat_member(settings.main_group_id,candidate["telegram_id"])
                actual_username=getattr(actual.user,"username",None)
                if actual_username and actual_username.casefold()==uname.casefold():
                    return candidate
                await conn.execute("UPDATE users SET username=$1 WHERE telegram_id=$2",
                    actual_username,candidate["telegram_id"])
            except Exception:
                pass
            return None

        if token.upper().startswith(f"{settings.member_id_prefix.upper()}-"):
            return await conn.fetchrow(
                """
                SELECT u.id, u.telegram_id, u.member_code, u.username, u.display_name, u.bio,
                       u.joined_at, u.message_count, r.name AS role_name, r.hierarchy_level,
                       COALESCE(m.status, 'Inactive') AS status
                FROM users u
                LEFT JOIN roles r ON u.role_id = r.id
                LEFT JOIN memberships m ON m.user_id = u.id
                WHERE UPPER(u.member_code) = UPPER($1)
                """,
                token,
            )

        if token.isdigit():
            return await get_member_record(int(token))

    return None


async def log_moderation_action(
    context: ContextTypes.DEFAULT_TYPE,
    actor,
    action: str,
    target_tg_id: int | None = None,
    details: str = "",
) -> None:
    if db.POOL is not None:
        try:
            async with db.POOL.acquire() as conn:
                await conn.execute("""INSERT INTO moderation_logs (action,actor_id,target_id,details)
                    VALUES ($1,$2,$3,$4)""",action[:64],actor.id,target_tg_id,details[:2000])
        except Exception:
            logging.getLogger(__name__).error("Audit entry could not be saved: %s",action[:64])

    target_line = f"\n• Target ID: <code>{target_tg_id}</code>" if target_tg_id else ""
    detail_line = f"\n• Detail: {html.escape(details)}" if details else ""
    log_text = (
        f"<b>{settings.circle_name} • AUDIT LOG</b>\n\n"
        f"• Action: <b>{html.escape(action)}</b>\n"
        f"• Actor: {actor.mention_html()} (<code>{actor.id}</code>)"
        f"{target_line}"
        f"{detail_line}"
    )
    try:
        await context.bot.send_message(
            chat_id=settings.log_group_id,
            text=log_text,
            parse_mode="HTML",
        )
    except Exception:
        pass
