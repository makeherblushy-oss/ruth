from telegram.ext import ContextTypes
from bot.config import settings
from bot.utils.permissions import is_owner


async def sync_telegram_group_admin(
    context: ContextTypes.DEFAULT_TYPE,
    target_tg_id: int,
    role_name: str,
) -> tuple[bool, str]:
    """
    Menyelaraskan jabatan bot ke hak Admin bawaan grup Telegram (MAIN_GROUP_ID).
    Hak Restrict Members dibatasi ke operator bot dan pemilik grup asli.
    Staff menggunakan aksi moderasi via bot, sesuai hierarki internal.
    """
    if is_owner(target_tg_id):
        return True, "Pemilik grup/bot tetap memegang hak tertinggi."

    chat_id = settings.main_group_id
    try:
        me=await context.bot.get_me()
        bot_member=await context.bot.get_chat_member(chat_id,me.id)
        if bot_member.status!="administrator" or not getattr(bot_member,"can_promote_members",False):
            return False,"Bot belum punya hak Promote Members di grup."
        actual=await context.bot.get_chat_member(chat_id,target_tg_id)
        if actual.status=="creator":
            return (role_name=="Founder","Pemilik grup Telegram; tidak perlu di-promote.")

        if role_name == "Member" and actual.status!="administrator":
            return True,"Target bukan admin Telegram."
        if role_name == "Member":
            await context.bot.promote_chat_member(
                chat_id=chat_id,
                user_id=target_tg_id,
                can_manage_chat=False,
                can_delete_messages=False,
                can_manage_video_chats=False,
                can_restrict_members=False,
                can_promote_members=False,
                can_change_info=False,
                can_invite_users=False,
                can_pin_messages=False,
            )
            after=await context.bot.get_chat_member(chat_id,target_tg_id)
            return (after.status!="administrator","Hak admin dicabut." if after.status!="administrator" else "Telegram masih menampilkan admin.")

        if role_name in ("Founder", "Co-Founder"):
            await context.bot.promote_chat_member(
                chat_id=chat_id,
                user_id=target_tg_id,
                can_manage_chat=True,
                can_delete_messages=True,
                can_manage_video_chats=True,
                can_restrict_members=False,
                can_promote_members=True,
                can_change_info=True,
                can_invite_users=True,
                can_pin_messages=True,
            )
        elif role_name in ("Head Administrator", "Administrator"):
            await context.bot.promote_chat_member(
                chat_id=chat_id,
                user_id=target_tg_id,
                can_manage_chat=True,
                can_delete_messages=True,
                can_manage_video_chats=True,
                can_restrict_members=False,
                can_promote_members=False,
                can_change_info=False,
                can_invite_users=True,
                can_pin_messages=True,
            )
        else:  # Moderator
            await context.bot.promote_chat_member(
                chat_id=chat_id,
                user_id=target_tg_id,
                can_manage_chat=True,
                can_delete_messages=True,
                can_manage_video_chats=False,
                can_restrict_members=False,
                can_promote_members=False,
                can_change_info=False,
                can_invite_users=False,
                can_pin_messages=True,
            )

        try:
            await context.bot.set_chat_administrator_custom_title(
                chat_id=chat_id,
                user_id=target_tg_id,
                custom_title=role_name[:16],
            )
        except Exception:
            pass

        after=await context.bot.get_chat_member(chat_id,target_tg_id)
        return (after.status=="administrator",f"Admin Telegram: {role_name}" if after.status=="administrator" else "Telegram belum mengonfirmasi perubahan.")

    except Exception as exc:
        return False, "Role internal tersimpan, tetapi Telegram menolak perubahan hak admin."
