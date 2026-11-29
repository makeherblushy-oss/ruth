import html
from telegram import Message, Update, User
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.handlers.dashboard import get_dynamic_setting, set_dynamic_setting
from bot.utils.permissions import log_moderation_action, require_role

DEFAULT_WELCOME = (
    "Selamat datang, {mention}.\n"
    "Ketik <code>/register</code> untuk mengaktifkan identitas dan VIP Card."
)

DEFAULT_BYE = (
    "<b>{name}</b> (<code>{id}</code>) telah meninggalkan <b>{circle}</b>."
)


def _extract_media(reply: Message | None) -> tuple[str | None, str | None]:
    """Mengambil tipe dan file_id dari stiker, GIF (animation), atau foto yang di-reply."""
    if not reply:
        return None, None
    if reply.sticker:
        return "sticker", reply.sticker.file_id
    if reply.animation:
        return "animation", reply.animation.file_id
    if reply.photo:
        return "photo", reply.photo[-1].file_id
    return None, None


def _render_greeting_text(template: str, user: User, member_count: int) -> str:
    username_str = f"@{user.username}" if user.username else html.escape(user.full_name)
    replacements = {
        "{mention}": user.mention_html(),
        "{name}": html.escape(user.full_name),
        "{username}": username_str,
        "{id}": f"<code>{user.id}</code>",
        "{circle}": html.escape(settings.circle_name),
        "{count}": str(member_count),
    }
    rendered = template
    for key, val in replacements.items():
        rendered = rendered.replace(key, val)
    return rendered


async def dispatch_greeting(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    user: User,
    kind: str,
    extra_footer: str = "",
) -> None:
    """Mengirim stiker/GIF (jika ada) diikuti pesan welcome/bye ke grup."""
    if db.POOL is None:
        return

    async with db.POOL.acquire() as conn:
        raw_text = await get_dynamic_setting(conn, f"{kind}_text")
        media_type = await get_dynamic_setting(conn, f"{kind}_media_type")
        media_id = await get_dynamic_setting(conn, f"{kind}_media_id")

    template = raw_text.strip() if raw_text.strip() else (
        DEFAULT_WELCOME if kind == "welcome" else DEFAULT_BYE
    )

    try:
        member_count = await context.bot.get_chat_member_count(chat_id)
    except Exception:
        member_count = 0

    body = _render_greeting_text(template, user, member_count)
    header = "NEW ARRIVAL" if kind == "welcome" else "MEMBER DEPARTURE"
    full_text = f"<b>{settings.circle_name} • {header}</b>\n\n{body}{extra_footer}"

    if media_type and media_id:
        try:
            if media_type == "sticker":
                await context.bot.send_sticker(chat_id=chat_id, sticker=media_id)
            elif media_type == "animation":
                await context.bot.send_animation(chat_id=chat_id, animation=media_id)
            elif media_type == "photo":
                await context.bot.send_photo(chat_id=chat_id, photo=media_id)
        except Exception:
            pass

    await context.bot.send_message(
        chat_id=chat_id,
        text=full_text,
        parse_mode="HTML",
    )


async def _handle_set_greeting(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str) -> None:
    if not update.message or not update.effective_user or db.POOL is None:
        return

    reply = update.message.reply_to_message
    media_type, media_id = _extract_media(reply)
    new_text = " ".join(context.args).strip()

    if not new_text and reply and reply.text and not media_type:
        new_text = reply.text.strip()

    if not new_text and not media_type:
        label = kind.upper()
        await update.message.reply_text(
            f"<b>Format /set{kind}:</b>\n"
            f"• <code>/set{kind} [Teks pesan]</code>\n"
            f"• Atau <b>reply Stiker / GIF / Foto</b> lalu ketik <code>/set{kind} [Teks opsional]</code>\n\n"
            f"<b>Placeholder tersedia:</b>\n"
            f"<code>{{mention}}</code>, <code>{{name}}</code>, <code>{{username}}</code>, "
            f"<code>{{id}}</code>, <code>{{circle}}</code>, <code>{{count}}</code>\n\n"
            f"Cek hasil: <code>/test{kind}</code> | Reset: <code>/clear{kind}</code> ({label})",
            parse_mode="HTML",
        )
        return

    async with db.POOL.acquire() as conn:
        if new_text:
            await set_dynamic_setting(conn, f"{kind}_text", new_text)
        if media_type and media_id:
            await set_dynamic_setting(conn, f"{kind}_media_type", media_type)
            await set_dynamic_setting(conn, f"{kind}_media_id", media_id)

    parts = []
    if new_text:
        parts.append("Teks diperbarui")
    if media_type:
        parts.append(f"Media <b>{media_type.upper()}</b> disimpan")

    await log_moderation_action(
        context,
        update.effective_user,
        f"SET_{kind.upper()}",
        details=", ".join(parts),
    )
    await update.message.reply_text(
        f"<b>✅ {kind.upper()} DIPERBARUI</b>\n\n"
        f"• Status: {', '.join(parts)}\n"
        f"• Ketik <code>/test{kind}</code> untuk melihat pratinjau.",
        parse_mode="HTML",
    )


@require_role("Administrator")
async def setwelcome_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_set_greeting(update, context, "welcome")


@require_role("Administrator")
async def setbye_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _handle_set_greeting(update, context, "bye")


@require_role("Administrator")
async def clearwelcome_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return
    async with db.POOL.acquire() as conn:
        await set_dynamic_setting(conn, "welcome_text", "")
        await set_dynamic_setting(conn, "welcome_media_type", "")
        await set_dynamic_setting(conn, "welcome_media_id", "")
    await update.message.reply_text("Pesan dan media <b>Welcome</b> telah direset ke bawaan.", parse_mode="HTML")


@require_role("Administrator")
async def clearbye_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or db.POOL is None:
        return
    async with db.POOL.acquire() as conn:
        await set_dynamic_setting(conn, "bye_text", "")
        await set_dynamic_setting(conn, "bye_media_type", "")
        await set_dynamic_setting(conn, "bye_media_id", "")
    await update.message.reply_text("Pesan dan media <b>Bye</b> telah direset ke bawaan.", parse_mode="HTML")


@require_role("Administrator")
async def testwelcome_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat or not update.effective_user:
        return
    await dispatch_greeting(context, update.effective_chat.id, update.effective_user, "welcome")


@require_role("Administrator")
async def testbye_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat or not update.effective_user:
        return
    await dispatch_greeting(context, update.effective_chat.id, update.effective_user, "bye")
