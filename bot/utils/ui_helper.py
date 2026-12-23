from telegram import CallbackQuery, InlineKeyboardMarkup, Message
from telegram.error import BadRequest
from telegram.ext import ContextTypes


async def smart_render(
    query: CallbackQuery,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> Message | None:
    """
    Mengubah tampilan pesan tombol tanpa menumpuk chat:
    - Jika pesan asal berupa teks -> edit langsung di tempat (in-place).
    - Jika pesan asal berupa foto/dokumen (misal bekas VIP Card) -> hapus lama & ganti 1 pesan bersih.
    """
    msg = query.message
    if not isinstance(msg, Message):
        return None

    chat_id = msg.chat_id
    is_media = bool(msg.photo or msg.document or msg.video or msg.animation)

    if not is_media:
        try:
            edited = await query.edit_message_text(
                text=text,
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
            if isinstance(edited, Message):
                context.user_data["ui_panel_msg_id"] = edited.message_id
                context.user_data["ui_panel_chat_id"] = edited.chat_id
                return edited
        except BadRequest as exc:
            if "Message is not modified" in str(exc):
                return msg
        except Exception:
            pass

    sent = await context.bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=reply_markup,
        parse_mode="HTML",
    )
    context.user_data["ui_panel_msg_id"] = sent.message_id
    context.user_data["ui_panel_chat_id"] = sent.chat_id
    try:
        await msg.delete()
    except Exception:
        pass
    return sent


async def edit_tracked_panel(
    context: ContextTypes.DEFAULT_TYPE,
    fallback_message: Message,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Meng-edit panel terakhir yang sedang terbuka setelah user mengirim input teks."""
    panel_chat_id = context.user_data.get("ui_panel_chat_id")
    panel_msg_id = context.user_data.get("ui_panel_msg_id")

    if panel_chat_id == fallback_message.chat_id and panel_msg_id:
        try:
            await context.bot.edit_message_text(
                chat_id=panel_chat_id,
                message_id=panel_msg_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
            return
        except Exception:
            pass

    sent = await fallback_message.reply_text(
        text=text,
        reply_markup=reply_markup,
        parse_mode="HTML",
    )
    context.user_data["ui_panel_msg_id"] = sent.message_id
    context.user_data["ui_panel_chat_id"] = sent.chat_id
