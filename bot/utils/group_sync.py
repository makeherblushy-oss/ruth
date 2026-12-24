"""Explicit, verified synchronization of Ruthless roles and Telegram admin rights."""
from telegram.ext import ContextTypes
from bot.config import settings
from bot.utils.permissions import is_owner, ROLE_LEVELS

# These flags apply to supergroups, not channels. Optional topic rights may be
# absent in Telegram's response for a non-forum group.
OPTIONAL_RIGHTS = {"can_manage_topics", "can_pin_messages"}
BASE_RIGHTS = {
    "can_manage_chat": False,
    "can_delete_messages": False,
    "can_manage_video_chats": False,
    "can_restrict_members": False,
    "can_promote_members": False,
    "can_change_info": False,
    "can_invite_users": False,
    "can_pin_messages": False,
    "can_manage_topics": False,
    "can_post_stories": False,
    "can_edit_stories": False,
    "can_delete_stories": False,
    "is_anonymous": False,
}
RIGHT_LABELS = {
    "can_manage_chat": "Manage Chat", "can_delete_messages": "Delete Messages",
    "can_manage_video_chats": "Video Chats", "can_restrict_members": "Restrict Members",
    "can_promote_members": "Promote Members", "can_change_info": "Change Info",
    "can_invite_users": "Invite Users", "can_pin_messages": "Pin Messages",
    "can_manage_topics": "Manage Topics", "can_post_stories": "Post Stories",
    "can_edit_stories": "Edit Stories", "can_delete_stories": "Delete Stories",
    "is_anonymous": "Anonymous Admin",
}


def rights_for_role(role_name):
    if role_name not in ROLE_LEVELS or role_name == "Founder":
        raise ValueError("Role Telegram perlu owner asli.")
    rights = dict(BASE_RIGHTS)
    if role_name != "Member":
        rights.update(can_manage_chat=True, can_delete_messages=True, can_pin_messages=True)
    if role_name in ("Co-Founder", "Head Administrator", "Administrator"):
        rights.update(can_manage_video_chats=True, can_invite_users=True)
    if role_name == "Co-Founder":
        rights.update(can_change_info=True)
    # Even another Co-Founder cannot promote an admin or restrict a member in
    # Telegram: those powers belong to the technical operator and group owner.
    return rights


def native_role_state(member, target_tg_id, role_name):
    """Compare every relevant right; never treat admin status alone as proof."""
    status = getattr(member, "status", None)
    if is_owner(target_tg_id):
        if role_name != "Co-Founder":
            return False, "Role operator harus Co-Founder; hak Telegram tidak diubah."
        if status == "creator":
            return True, "Operator adalah pemilik grup; hak Telegram tidak diubah."
        if status != "administrator" or getattr(member, "can_restrict_members", False) is not True:
            return False, "Operator Co-Founder; cek hak Restrict Members di Telegram."
        return True, "Operator Co-Founder; hak Telegram dikelola langsung oleh pemilik grup."
    if status == "creator":
        return role_name == "Founder", "Pemilik grup asli harus ber-role Founder."
    if role_name == "Founder":
        return False, "Founder bukan pemilik grup Telegram saat ini."
    if status not in ("member", "administrator", "restricted") or (
        status == "restricted" and not getattr(member, "is_member", False)
    ):
        return False, "Target bukan anggota grup aktif."
    if role_name == "Member":
        return status != "administrator", "Target masih admin Telegram." if status == "administrator" else "Hak admin tidak ada."
    if role_name not in ROLE_LEVELS or status != "administrator":
        return False, "Role staff belum menjadi admin Telegram."
    mismatch = []
    for key, expected in rights_for_role(role_name).items():
        value = getattr(member, key, None)
        if value is None and key in OPTIONAL_RIGHTS:
            value = False
        if value is not expected:
            mismatch.append(RIGHT_LABELS[key])
    if mismatch:
        return False, "Hak Telegram berbeda/belum terverifikasi: " + ", ".join(mismatch)
    title = getattr(member, "custom_title", None)
    if title != role_name[:16]:
        return True, f"Hak admin cocok ({role_name}); gelar Telegram belum cocok."
    return True, f"Hak admin Telegram cocok: {role_name}."


async def get_native_role(bot, target_tg_id):
    try:
        return await bot.get_chat_member(settings.main_group_id, target_tg_id)
    except Exception:
        return None


async def sync_telegram_group_admin(
    context: ContextTypes.DEFAULT_TYPE,
    target_tg_id: int,
    role_name: str,
) -> tuple[bool, str]:
    """Apply rights only on an explicit caller request and verify afterwards.

    The real owner and technical operator are never changed by the bot. If
    Telegram refuses to edit a manually assigned admin, report drift instead
    of claiming the operation was successful.
    """
    chat_id = settings.main_group_id
    actual = await get_native_role(context.bot, target_tg_id)
    if actual is None:
        return False, "Status Telegram target belum bisa diverifikasi."
    ok, note = native_role_state(actual, target_tg_id, role_name)
    if is_owner(target_tg_id) or actual.status == "creator" or role_name == "Founder":
        return ok, note
    if role_name not in ROLE_LEVELS:
        return False, "Role tidak valid."
    if actual.status not in ("member", "administrator", "restricted") or (
        actual.status == "restricted" and not getattr(actual, "is_member", False)
    ):
        return False, "Target bukan anggota grup aktif."
    if role_name != "Member" and actual.status == "restricted":
        return False, "Target memiliki pembatasan Telegram; jangan menghapusnya melalui promosi."
    # Idempotent operation; if rights and title already match, no mutation.
    if ok and (role_name == "Member" or getattr(actual, "custom_title", None) == role_name[:16]):
        return True, note
    try:
        me = await context.bot.get_me()
        bot_member = await context.bot.get_chat_member(chat_id, me.id)
        if bot_member.status != "administrator" or not getattr(bot_member, "can_promote_members", False):
            return False, "Bot belum punya hak Promote Members di grup."
        if actual.status == "administrator" and not getattr(actual, "can_be_edited", False):
            return False, "Admin ini tidak bisa diedit oleh bot. Pemilik grup harus menyesuaikan haknya."
        if not ok:
            await context.bot.promote_chat_member(chat_id=chat_id, user_id=target_tg_id, **rights_for_role(role_name))
        if role_name != "Member":
            try:
                await context.bot.set_chat_administrator_custom_title(
                    chat_id=chat_id, user_id=target_tg_id, custom_title=role_name[:16])
            except Exception:
                pass
        after = await get_native_role(context.bot, target_tg_id)
        if after is None:
            return False, "Perubahan diminta; hak Telegram belum dapat diverifikasi."
        return native_role_state(after, target_tg_id, role_name)
    except Exception:
        # A network error can follow a successful mutation. Re-read the actual
        # rights rather than assuming it failed or reissuing the same action.
        after = await get_native_role(context.bot, target_tg_id)
        if after is not None:
            ok, note = native_role_state(after, target_tg_id, role_name)
            if ok:
                return True, note
        return False, "Telegram menolak perubahan atau hak belum dapat dikonfirmasi."
