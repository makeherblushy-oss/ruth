"""Membership identity and verification. Telegram UID is the stable identity."""
from bot import database as db
from bot.config import settings
from telegram.constants import ChatMemberStatus

def present(member):
    return member.status in ("member", "administrator", "creator") or (
        member.status == "restricted" and bool(getattr(member, "is_member", False))
    )

async def ensure_registered(user, *, activate=False, telegram_status=None):
    """Atomic creation/rejoin; never replaces Member ID, name/bio or roles."""
    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1::bigint)", user.id)
            existing = await conn.fetchrow(
                "SELECT id, member_code FROM users WHERE telegram_id=$1", user.id)
            if existing:
                await conn.execute("UPDATE users SET username=$1 WHERE id=$2", user.username, existing["id"])
                if telegram_status=="creator" and user.id!=settings.owner_id:
                    await conn.execute("UPDATE users SET role_id=(SELECT id FROM roles WHERE name='Founder') WHERE id=$1",existing["id"])
                if activate:
                    await conn.execute("""INSERT INTO memberships(user_id,status) VALUES($1,'Active')
                        ON CONFLICT(user_id) DO UPDATE SET status='Active', updated_at=NOW()
                        WHERE memberships.status IN ('Left','Inactive')""", existing["id"])
                return existing["member_code"], False
            role = "Co-Founder" if user.id == settings.owner_id else ("Founder" if telegram_status=="creator" else "Member")
            role_id = await conn.fetchval("SELECT id FROM roles WHERE name=$1", role)
            uid = await conn.fetchval("""INSERT INTO users (telegram_id,username,display_name,role_id)
                VALUES ($1,$2,$3,$4) RETURNING id""", user.id, user.username,
                (user.full_name or user.first_name or "Member")[:64],role_id)
            code = f"{settings.member_id_prefix}-{uid:04d}"
            await conn.execute("UPDATE users SET member_code=$1 WHERE id=$2",code,uid)
            await conn.execute("INSERT INTO memberships (user_id,status) VALUES($1,'Active')",uid)
            return code, True

async def sync_membership(telegram_id, status):
    async with db.POOL.acquire() as conn:
        await conn.execute("""UPDATE memberships m SET status=$2,updated_at=NOW()
            FROM users u WHERE u.id=m.user_id AND u.telegram_id=$1
            AND (m.status != 'Banned' OR $2='Banned')""",telegram_id,status)
