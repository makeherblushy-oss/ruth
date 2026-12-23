"""Single verified Telegram moderation path for manual operations and automation."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from telegram import ChatPermissions
from bot import database as db
from bot.config import settings

@dataclass
class Outcome:
    ok: bool
    message: str

def can_target(actor, actor_record, target, *, min_level=5):
    if not actor or not target or actor.id == target["telegram_id"] or target["telegram_id"] == settings.owner_id or (target["hierarchy_level"] or 6)==1:
        return False
    # OWNER_ID is the technical bot operator, not the social Founder.
    level = ((actor_record or {}).get("hierarchy_level") or 2) if actor.id==settings.owner_id else ((actor_record or {}).get("hierarchy_level") or 6)
    return level <= min_level and level < (target["hierarchy_level"] or 6)

def can_assign(actor, actor_record, target, new_level):
    if not actor or not target or actor.id==target["telegram_id"] or target["telegram_id"]==settings.owner_id:
        return False
    # Existing Founder cannot be demoted through the bot by the technical operator.
    if (target["hierarchy_level"] or 6)==1 and new_level!=1:
        return False
    if actor.id==settings.owner_id:
        return True
    return can_target(actor,actor_record,target,min_level=3) and ((actor_record or {}).get("hierarchy_level") or 6)<new_level

def target_chat(update):
    chat=update.effective_chat
    if chat and chat.type in ("group","supergroup") and chat.id in settings.allowed_group_ids:
        return chat.id
    return settings.main_group_id

async def can_manage_mute(bot,actor_id):
    """Manual mute/unmute exclusively technical operator and actual group creator."""
    if actor_id==settings.owner_id:
        return True
    try:
        return (await bot.get_chat_member(settings.main_group_id,actor_id)).status=="creator"
    except Exception:
        return False

async def change_restriction(bot, chat_id, telegram_id, action, *, actor_id, minutes=30, reason=""):
    """Reserve an operation, ask Telegram, verify actual state, then finalize DB.
    A lost response is flagged unknown, never reported as success."""
    if action in ("mute","unmute") and not await can_manage_mute(bot,actor_id):
        return Outcome(False,"Mute dan unmute khusus operator bot dan pemilik grup Telegram.")
    if chat_id not in set(settings.allowed_group_ids) | {settings.main_group_id} or telegram_id==settings.owner_id:
        return Outcome(False,"Target/grup tidak diizinkan.")
    try:
        me=await bot.get_me()
        bot_member=await bot.get_chat_member(chat_id,me.id)
        if bot_member.status!="administrator" or not getattr(bot_member,"can_restrict_members",False):
            return Outcome(False,"Bot belum memiliki izin Restrict Members di grup ini.")
        before=await bot.get_chat_member(chat_id,telegram_id)
        if before.status in ("administrator","creator"):
            return Outcome(False,"Target adalah admin/owner Telegram. Haknya tidak bisa dibatasi oleh bot.")
        if action=="unmute" and before.status=="kicked":
            return Outcome(False,"Target diban; gunakan Unban.")
        if action in ("mute","kick","ban") and before.status=="left":
            return Outcome(False,"Target sudah tidak berada di grup.")
    except Exception:
        return Outcome(False,"Tidak bisa mengecek hak atau status Telegram. Coba lagi.")
    if action not in {"mute","unmute","kick","ban","unban"}:
        return Outcome(False,"Aksi tidak dikenal.")
    if action=="mute" and not 1<=minutes<=365*1440:
        return Outcome(False,"Durasi mute harus 1 menit–365 hari.")
    expires=datetime.now(timezone.utc)+timedelta(minutes=minutes) if action=="mute" else None
    async with db.POOL.acquire() as conn:
        op=await conn.fetchval("""INSERT INTO moderation_operations(chat_id,telegram_id,actor_id,action,reason,expires_at)
            VALUES($1,$2,$3,$4,$5,$6) RETURNING id""",chat_id,telegram_id,actor_id,action,reason[:500],expires)
    error=False
    try:
        if action=="mute":
            await bot.restrict_chat_member(chat_id,telegram_id,permissions=ChatPermissions.no_permissions(),
                use_independent_chat_permissions=True,until_date=expires)
        elif action=="unmute":
            if before.status=="restricted":
                await bot.restrict_chat_member(chat_id,telegram_id,permissions=ChatPermissions.all_permissions(),
                    use_independent_chat_permissions=True)
        elif action=="ban":
            await bot.ban_chat_member(chat_id,telegram_id)
        elif action=="unban":
            await bot.unban_chat_member(chat_id,telegram_id,only_if_banned=True)
        elif action=="kick":
            await bot.ban_chat_member(chat_id,telegram_id)
            await bot.unban_chat_member(chat_id,telegram_id,only_if_banned=True)
    except Exception:
        error=True
    try:
        after=await bot.get_chat_member(chat_id,telegram_id)
        actual=after.status
    except Exception:
        actual="unknown"
    expected={"mute":{"restricted"},"unmute":{"member","left"},"ban":{"kicked"},"kick":{"left"},"unban":{"left","member","restricted"}}[action]
    ok=actual in expected
    if action=="mute" and ok:
        ok=not getattr(after,"can_send_messages",True)
    # If Telegram returned an error but the expected state is observed, reflect the
    # actual state, not a fabricated error or an assumed success.
    result="success" if ok else ("unknown" if actual=="unknown" else "failed")
    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            await conn.execute("UPDATE moderation_operations SET result=$1,actual_status=$2,finished_at=NOW() WHERE id=$3",
                result,actual,op)
            if ok and chat_id==settings.main_group_id:
                status={"restricted":"Restricted","member":"Active","left":"Left","kicked":"Banned"}[actual]
                await conn.execute("""UPDATE memberships m SET status=$1,updated_at=NOW(),updated_by=$2
                    FROM users u WHERE u.id=m.user_id AND u.telegram_id=$3""",status,actor_id,telegram_id)
    if not ok:
        return Outcome(False,f"Belum berhasil. Status Telegram: {actual}. Periksa hak bot dan grup yang benar. (Kasus #{op})")
    labels={"mute":"Akses komunikasi dibatasi","unmute":"Akses komunikasi dipulihkan","ban":"Anggota diban",
        "unban":"Ban dicabut; anggota belum tentu masuk kembali","kick":"Anggota dikeluarkan"}
    return Outcome(True,f"{labels[action]} · #{op}")

async def sync_actual_state(bot, telegram_id, chat_id):
    member=await bot.get_chat_member(chat_id,telegram_id)
    status={"restricted":"Restricted","member":"Active","administrator":"Active","creator":"Active","left":"Left","kicked":"Banned"}.get(member.status)
    if status and chat_id==settings.main_group_id:
        async with db.POOL.acquire() as conn:
            await conn.execute("""UPDATE memberships m SET status=$1,updated_at=NOW() FROM users u
                WHERE u.id=m.user_id AND u.telegram_id=$2 AND m.status IN ('Restricted','Banned')""",status,telegram_id)
    return member
