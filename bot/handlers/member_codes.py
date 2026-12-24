"""One-time, operator-confirmed compaction of public Member ID codes only."""
import hashlib
import io
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from bot import database as db
from bot.config import settings

KEY="member_code_compaction_preview"
DONE="member_code_compaction_done"
MAX_MEMBERS=1000
PREVIEW_TTL=300


class CompactionRefused(Exception):
    """Safe refusal; any enclosing transaction rolls back."""


@dataclass(frozen=True)
class Move:
    uid: int
    telegram_id: int
    old: str
    new: str
    name: str


def make_plan(rows,prefix):
    """Retain numeric public-code order, including inactive/banned members."""
    if len(rows)>MAX_MEMBERS:
        raise CompactionRefused(f"Lebih dari {MAX_MEMBERS} member. Hubungi operator database untuk audit.")
    if not prefix or len(prefix)+5>32:
        raise CompactionRefused("Prefix Member ID tidak valid.")
    parsed=[]
    numbers=set()
    for row in rows:
        code=row["member_code"]
        match=re.fullmatch(re.escape(prefix)+r"-([0-9]+)",code or "")
        if not match:
            raise CompactionRefused("Ada Member ID kosong/nonstandar. Audit data sebelum merapikan.")
        n=int(match.group(1))
        if n<1 or code!=f"{prefix}-{n:04d}" or n in numbers:
            raise CompactionRefused("Ada Member ID nonstandar/duplikat. Audit data sebelum merapikan.")
        numbers.add(n)
        parsed.append((n,row))
    return tuple(Move(row["id"],row["telegram_id"],row["member_code"],
                      f"{prefix}-{index:04d}",(row.get("display_name") or "Member"))
                 for index,(_,row) in enumerate(sorted(parsed,key=lambda pair:pair[0]),1))


def plan_digest(plan):
    # Bind IDs and Telegram UIDs, not display names (which may be edited).
    raw=json.dumps([(m.uid,m.telegram_id,m.old,m.new) for m in plan],separators=(",",":"))
    return hashlib.sha256(raw.encode()).hexdigest()


async def read_plan(conn,*,lock=False):
    query="""SELECT id,telegram_id,member_code,display_name FROM users ORDER BY id LIMIT $1"""
    if lock:query+=" FOR UPDATE"
    rows=await conn.fetch(query,MAX_MEMBERS+1)
    return make_plan(rows,settings.member_id_prefix)


async def compact(expected, actor, batch):
    """All-or-nothing. A stale preview or retry cannot modify any rows."""
    if actor!=settings.owner_id:
        raise CompactionRefused("Hanya operator bot yang diizinkan.")
    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SET LOCAL lock_timeout='5s'")
            await conn.execute("SELECT pg_advisory_xact_lock(20261224017)")
            # Exact high-water seed used by lifecycle.ensure_registered; locking
            # the same row before taking a table write lock serializes allocations.
            await conn.execute("""INSERT INTO bot_settings(key,value)
                SELECT 'member_code_highwater',GREATEST(
                    COALESCE(MAX(substring(member_code FROM '-([0-9]+)$')::numeric),0),
                    COALESCE(pg_sequence_last_value(pg_get_serial_sequence('users','id')::regclass),0)
                )::text FROM users ON CONFLICT(key) DO NOTHING""")
            await conn.fetchval("""SELECT value FROM bot_settings
                WHERE key='member_code_highwater' FOR UPDATE""")
            if await conn.fetchval("SELECT value FROM bot_settings WHERE key=$1",DONE):
                raise CompactionRefused("Member ID pernah dirapikan. Aksi ini hanya sekali.")
            # The allocator shares the advisory lock. Row locks protect every
            # existing identity while unrelated profile writes wait for commit.
            plan=await read_plan(conn,lock=True)
            if plan_digest(plan)!=expected:
                raise CompactionRefused("Daftar member berubah. Buka /rapikanid dan periksa preview terbaru.")
            changed=[m for m in plan if m.old!=m.new]
            if not changed:
                raise CompactionRefused("Member ID sudah berurutan; tidak ada perubahan.")

            # Two phases avoid collisions with the UNIQUE member_code constraint,
            # even when a new code was previously someone's old code. Temporary
            # codes cannot collide with the canonical prefix or escape transaction.
            temporary={}
            token=secrets.token_hex(7)
            existing={m.old for m in plan}|{m.new for m in plan}
            for m in changed:
                tmp=f"~{token}:{m.uid}"
                if len(tmp)>32 or tmp in existing:
                    raise CompactionRefused("Kode sementara tidak aman.")
                temporary[m.uid]=tmp
                result=await conn.execute("""UPDATE users SET member_code=$1
                    WHERE id=$2 AND telegram_id=$3 AND member_code=$4""",
                    tmp,m.uid,m.telegram_id,m.old)
                if result!="UPDATE 1":raise CompactionRefused("Data berubah; seluruh perubahan dibatalkan.")
            for m in changed:
                result=await conn.execute("""UPDATE users SET member_code=$1
                    WHERE id=$2 AND telegram_id=$3 AND member_code=$4""",
                    m.new,m.uid,m.telegram_id,temporary[m.uid])
                if result!="UPDATE 1":raise CompactionRefused("Data berubah; seluruh perubahan dibatalkan.")
                # Immutable internal identity accompanies every before/after code.
                details=json.dumps(dict(batch=batch,user_id=m.uid,old=m.old,new=m.new),separators=(",",":"))
                await conn.execute("""INSERT INTO moderation_logs(chat_id,actor_id,target_id,action,details)
                    VALUES($1,$2,$3,'MEMBER_CODE_RENUMBER',$4)""",settings.main_group_id,actor,m.telegram_id,details)

            await conn.execute("""UPDATE bot_settings SET value=$1,updated_at=NOW()
                WHERE key='member_code_highwater'""",str(len(plan)))
            marker=json.dumps(dict(batch=batch,changed=len(changed),total=len(plan),
                                   at=datetime.now(timezone.utc).isoformat()),separators=(",",":"))
            await conn.execute("INSERT INTO bot_settings(key,value) VALUES($1,$2)",DONE,marker)
            return len(changed),len(plan)


def operator_pm(user,chat):
    return bool(user and chat and user.id==settings.owner_id and chat.type=="private" and chat.id==user.id)


async def rapikanid_cmd(update,context):
    if not operator_pm(update.effective_user,update.effective_chat):
        if update.message:await update.message.reply_text("Aksi ini hanya untuk operator bot di chat pribadi.")
        return
    if not update.message or db.POOL is None:return
    context.user_data.pop(KEY,None)
    try:
        async with db.POOL.acquire() as conn:
            if await conn.fetchval("SELECT value FROM bot_settings WHERE key=$1",DONE):
                await update.message.reply_text("Member ID sudah pernah dirapikan. Tidak ada perubahan.");return
            plan=await read_plan(conn)
    except CompactionRefused as exc:
        await update.message.reply_text(str(exc));return
    except Exception:
        await update.message.reply_text("Preview belum bisa dibuat. Tidak ada data berubah.");return
    changes=[m for m in plan if m.old!=m.new]
    if not changes:
        await update.message.reply_text("Member ID sudah berurutan. Tidak ada perubahan.");return
    nonce=secrets.token_hex(12)
    lines=[f"{m.old} → {m.new} · {' '.join(m.name.split())[:64]}" for m in changes]
    text=(f"RAPIKAN MEMBER ID\n\n{len(changes)} ID berubah · {len(plan)} member total\n"
          "Hanya kode Member ID publik. Nama, akun Telegram, role, status, dan data internal tidak berubah. "
          "Kode lama tidak menjadi alias; kartu lama harus dibuat ulang.\n\n")
    preview="\n".join(lines)
    if len(text)+len(preview)>3500:
        attachment=io.BytesIO(preview.encode("utf-8"));attachment.name="preview-member-id.txt"
        await update.message.reply_document(document=attachment,caption="Daftar lengkap perubahan. Periksa sebelum konfirmasi.")
        text+="Daftar lengkap ada di dokumen di atas."
    else:
        text+=preview
    markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("Konfirmasi rapikan",callback_data=f"compactid:yes:{nonce}")],
        [InlineKeyboardButton("Batal",callback_data=f"compactid:no:{nonce}")],
    ])
    msg=await update.message.reply_text(text,reply_markup=markup)
    context.user_data[KEY]=dict(nonce=nonce,digest=plan_digest(plan),expires=monotonic()+PREVIEW_TTL,
                                 chat=update.effective_chat.id,message=msg.message_id)


async def _notify_result(query,context,text):
    try:await query.edit_message_text(text,reply_markup=None)
    except Exception:
        await context.bot.send_message(query.from_user.id,text)


async def rapikanid_callback(update,context):
    q=update.callback_query
    if not q or not q.message:return
    if not operator_pm(q.from_user,q.message.chat):
        await q.answer("Aksi ini hanya untuk operator bot.",show_alert=True);return
    parts=(q.data or "").split(":")
    state=context.user_data.get(KEY)
    if (len(parts)!=3 or parts[1] not in ("yes","no") or not state
            or not secrets.compare_digest(parts[2],state["nonce"])
            or state["chat"]!=q.message.chat_id or state["message"]!=q.message.message_id
            or monotonic()>state["expires"]):
        await q.answer("Preview tidak berlaku. Buka /rapikanid lagi.",show_alert=True);return
    context.user_data.pop(KEY,None)
    if parts[1]=="no":
        await q.answer("Dibatalkan")
        await _notify_result(q,context,"Dibatalkan. Tidak ada perubahan.");return
    await q.answer("Memproses…")
    try:
        count,total=await compact(state["digest"],q.from_user.id,parts[2])
    except CompactionRefused as exc:
        await _notify_result(q,context,str(exc));return
    except Exception:
        await _notify_result(q,context,"Hasil belum dapat dipastikan. Cek /rapikanid sebelum mencoba ulang.");return
    # Any old staff/member form may mention a code displayed before renumber.
    for key in ("admin_awaiting","mem_awaiting","ui_panel_chat_id","ui_panel_msg_id"):
        context.user_data.pop(key,None)
    await _notify_result(q,context,f"Member ID dirapikan. {count} kode diperbarui; {total} member total.\n"
                         "Data dan Telegram ID tetap sama. Buka ulang Member Hub dan buat ulang Member Pass. "
                         "Gunakan kode terbaru untuk tindakan staff.")
