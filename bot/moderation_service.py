"""Verified moderation operations; preserve Telegram permissions unrelated to mute."""
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from telegram import ChatPermissions
from bot import database as db
from bot.config import settings
from bot.lifecycle import classify_membership, membership_operation_lock, present, text_access, active_sanction, pending_gate

@dataclass
class Outcome:
    ok: bool
    message: str

def can_target(actor, actor_record, target, *, min_level=5):
    if not actor or not target or actor.id == target["telegram_id"] or target["telegram_id"] == settings.owner_id or (target["hierarchy_level"] or 6)==1:
        return False
    level = ((actor_record or {}).get("hierarchy_level") or 2) if actor.id==settings.owner_id else ((actor_record or {}).get("hierarchy_level") or 6)
    return level <= min_level and level < (target["hierarchy_level"] or 6)

def can_assign(actor, actor_record, target, new_level):
    if not actor or not target or actor.id==target["telegram_id"] or target["telegram_id"]==settings.owner_id:
        return False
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
    if actor_id==settings.owner_id:
        return True
    try:
        return (await bot.get_chat_member(settings.main_group_id,actor_id)).status=="creator"
    except Exception:
        return False

# Explicit native restriction fields. Do not copy membership metadata such as
# user IDs, dates, custom titles or admin rights into ChatPermissions.
_PERMISSION_KEYS=tuple(ChatPermissions.all_permissions().to_dict().keys())

def _snapshot(member):
    if member.status=="member":
        return {"kind":"default"}
    if member.status=="restricted" and text_access(member):
        return {"kind":"custom","permissions":{k:bool(getattr(member,k,False)) for k in _PERMISSION_KEYS}}
    return None

async def _restore_permissions(bot,chat_id,raw):
    try:
        obj=json.loads(raw) if isinstance(raw,str) else raw
    except (TypeError,ValueError):
        obj=None
    if isinstance(obj,dict) and obj.get("kind")=="custom":
        original=obj.get("permissions") or {}
        return ChatPermissions(**{k:bool(original.get(k,False)) for k in _PERMISSION_KEYS})
    # Telegram all-true clears individual restrictions (group defaults continue
    # to apply); old manual mute with no snapshot should use group policy,
    # not grant individual freedoms which could exceed it.
    if isinstance(obj,dict) and obj.get("kind")=="default":
        return ChatPermissions.all_permissions()
    chat=await bot.get_chat(chat_id)
    policy=getattr(chat,"permissions",None)
    if not policy:
        raise RuntimeError("Default group permission unavailable")
    return policy

async def change_restriction(bot, chat_id, telegram_id, action, *, actor_id, minutes=30, reason=""):
    if action in ("mute","unmute") and not await can_manage_mute(bot,actor_id):
        return Outcome(False,"Mute dan unmute khusus operator bot dan pemilik grup Telegram.")
    if chat_id not in set(settings.allowed_group_ids) | {settings.main_group_id} or telegram_id==settings.owner_id:
        return Outcome(False,"Target/grup tidak diizinkan.")
    if action not in {"mute","unmute","kick","ban","unban"}:
        return Outcome(False,"Aksi tidak dikenal.")
    if action=="mute" and not 1<=minutes<=365*1440:
        return Outcome(False,"Durasi mute harus 1 menit–365 hari.")
    async with membership_operation_lock(telegram_id):
        return await _change_locked(bot,chat_id,telegram_id,action,actor_id,minutes,reason)

async def _change_locked(bot,chat_id,telegram_id,action,actor_id,minutes,reason):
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
        if action in ("mute","unmute","kick") and not present(before):
            return Outcome(False,"Target sudah tidak berada di grup.")
        if action=="ban" and before.status=="left":
            return Outcome(False,"Target sudah tidak berada di grup.")
    except Exception:
        return Outcome(False,"Tidak bisa mengecek hak atau status Telegram. Coba lagi.")
    expires=datetime.now(timezone.utc)+timedelta(minutes=minutes) if action=="mute" else None
    # Preserve earlier snapshot when extending an existing mute, not the mute itself.
    async with db.POOL.acquire() as conn:
        pending_gate=await conn.fetchrow("""SELECT restriction_state FROM verification_sessions
            WHERE chat_id=$1 AND telegram_id=$2 AND completed_at IS NULL""",chat_id,telegram_id)
        gate_only=False
        if action=="unmute" and pending_gate and pending_gate["restriction_state"]!="planned":
            # A deliberate operator unmute resolves the punishment, not the
            # independent join gate. The member must complete verification.
            active_mute=await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM moderation_operations o
                WHERE o.chat_id=$1 AND o.telegram_id=$2 AND o.action='mute'
                AND o.result IN ('success','pending','unknown')
                AND (o.expires_at IS NULL OR o.expires_at>NOW())
                AND NOT EXISTS(SELECT 1 FROM moderation_operations x WHERE x.chat_id=o.chat_id
                AND x.telegram_id=o.telegram_id AND x.id>o.id AND x.action='unmute' AND x.result='success'))""",
                chat_id,telegram_id)
            if not active_mute:
                return Outcome(False,"Verifikasi masuk masih pending. Minta member membuka /start untuk menyelesaikannya.")
            gate_only=True
        old=await conn.fetchval("""SELECT previous_permissions FROM moderation_operations
            WHERE chat_id=$1 AND telegram_id=$2 AND action='mute'
            AND result IN ('pending','success','unknown') AND previous_permissions IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM moderation_operations x
                WHERE x.chat_id=$1 AND x.telegram_id=$2 AND x.id>moderation_operations.id
                AND x.action='unmute' AND x.result='success')
            ORDER BY id DESC LIMIT 1""",chat_id,telegram_id)
        snapshot=_snapshot(before)
        stored=json.dumps(snapshot) if snapshot else old
        # Fixture/legacy malformed values cannot be restored as a permission snapshot.
        if not isinstance(stored,str):
            stored=None
        if action=="unmute" and not gate_only and not text_access(before):
            try:
                perms=await _restore_permissions(bot,chat_id,stored)
            except Exception:
                return Outcome(False,"Izin sebelum mute belum bisa dipastikan. Periksa izin grup atau pulihkan lewat Telegram.")
            if not perms.can_send_messages:
                return Outcome(False,"Izin grup saat ini masih menutup chat. Periksa mode lock sebelum unmute.")
        op=await conn.fetchval("""INSERT INTO moderation_operations(chat_id,telegram_id,actor_id,action,reason,expires_at,previous_permissions)
            VALUES($1,$2,$3,$4,$5,$6,$7) RETURNING id""",chat_id,telegram_id,actor_id,action,reason[:500],expires,stored if action=="mute" else None)
    try:
        if action=="mute":
            await bot.restrict_chat_member(chat_id,telegram_id,permissions=ChatPermissions.no_permissions(),
                use_independent_chat_permissions=True,until_date=expires)
        elif action=="unmute":
            if not gate_only and not text_access(before):
                await bot.restrict_chat_member(chat_id,telegram_id,permissions=perms,use_independent_chat_permissions=True)
        elif action=="ban":
            await bot.ban_chat_member(chat_id,telegram_id)
        elif action=="unban":
            await bot.unban_chat_member(chat_id,telegram_id,only_if_banned=True)
        elif action=="kick":
            await bot.ban_chat_member(chat_id,telegram_id)
            await bot.unban_chat_member(chat_id,telegram_id,only_if_banned=True)
    except Exception:
        pass  # A timeout can occur after the action succeeded; observe state.
    try:
        after=await bot.get_chat_member(chat_id,telegram_id)
        actual=after.status
        status=classify_membership(after)
    except Exception:
        actual="unknown";status=None
    ok=(status=="Restricted" if action=="mute" else
        (status=="Restricted" if gate_only else status=="Active") if action=="unmute" else
        status=="Banned" if action=="ban" else
        status=="Left" if action=="kick" else
        status in ("Left","Active","Restricted"))
    partial=action=="kick" and status=="Banned"
    result="success" if ok else "partial" if partial else "unknown" if actual=="unknown" else "failed"
    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            await conn.execute("UPDATE moderation_operations SET result=$1,actual_status=$2,finished_at=NOW() WHERE id=$3",
                result,actual,op)
            if (ok or partial) and chat_id==settings.main_group_id and status and not (action=="unmute" and pending_gate):
                await conn.execute("""UPDATE memberships m SET status=$1,updated_at=NOW(),updated_by=$2
                    FROM users u WHERE u.id=m.user_id AND u.telegram_id=$3""",status,actor_id,telegram_id)
    if partial:
        return Outcome(False,f"Kick sebagian berhasil: target masih diban di Telegram. Gunakan Unban untuk memulihkan. (Kasus #{op})")
    if not ok:
        return Outcome(False,f"Belum berhasil. Status Telegram: {actual}. Periksa hak bot dan grup yang benar. (Kasus #{op})")
    if ok and action=="unmute" and pending_gate:
        return Outcome(True,f"Sanksi manual dicabut. Verifikasi masuk tetap wajib melalui /start. · #{op}")
    labels={"mute":"Akses komunikasi dibatasi","unmute":"Akses komunikasi dipulihkan","ban":"Anggota diban",
        "unban":"Ban dicabut; anggota belum tentu masuk kembali","kick":"Anggota dikeluarkan"}
    return Outcome(True,f"{labels[action]} · #{op}")

async def sync_actual_state(bot, telegram_id, chat_id):
    async with membership_operation_lock(telegram_id) as conn:
        member=await bot.get_chat_member(chat_id,telegram_id)
        status=classify_membership(member)
        if status and chat_id==settings.main_group_id:
            if status=="Active" and (await active_sanction(conn,telegram_id) or await pending_gate(conn,telegram_id)):
                return member
            await conn.execute("""UPDATE memberships m SET status=$1,updated_at=NOW() FROM users u
                WHERE u.id=m.user_id AND u.telegram_id=$2 AND m.status IS DISTINCT FROM $1
                  AND (m.status!='Banned' OR $1='Banned')""",status,telegram_id)
        return member
