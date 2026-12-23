"""Membership identity and verification. Telegram UID is the stable identity."""
from bot import database as db
from bot.config import settings
from telegram.constants import ChatMemberStatus

def present(member):
    return member.status in ("member", "administrator", "creator") or (
        member.status == "restricted" and bool(getattr(member, "is_member", False))
    )

def text_access(member):
    """A media-only restriction is not a text mute."""
    return member.status in ("member","administrator","creator") or (
        member.status=="restricted" and bool(getattr(member,"is_member",False))
        and getattr(member,"can_send_messages",False) is True
    )


async def registration_block_reason(member,telegram_id):
    """Do not bypass join verification or a genuine Telegram mute."""
    if not present(member):
        return "not_member"
    async with db.POOL.acquire() as conn:
        pending=await conn.fetchrow("""SELECT nonce FROM verification_sessions
            WHERE chat_id=$1 AND telegram_id=$2 AND completed_at IS NULL""",
            settings.main_group_id,telegram_id)
    if pending:
        return "pending_verification"
    if not text_access(member):
        return "muted"
    return None


def registration_message(reason):
    return {
        "not_member":"Akun Telegram ini belum terdaftar sebagai anggota grup utama. Join grup utama dulu, lalu buka /start.",
        "pending_verification":"Verifikasi masuk grup belum selesai. Tekan tombol Verifikasi & masuk milikmu di grup. Jika tombol tidak ada, hubungi staff.",
        "muted":"Akunmu masih dibatasi untuk chat di grup utama. Hubungi pemilik grup atau operator.",
        "unavailable":"Keanggotaan belum bisa dicek. Coba lagi atau hubungi staff.",
        "storage":"Pendaftaran belum berhasil disimpan. Hubungi staff; tidak perlu mengulang berkali-kali.",
    }.get(reason,"Pendaftaran belum selesai. Hubungi staff.")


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
            # Legacy production databases may enforce NOT NULL on member_code.
            # Allocate the sequence value, derive the public ID and insert BOTH
            # within the same statement; never insert a temporary null Member ID.
            # Sequence gaps after rolled-back registrations are intentional.
            for _ in range(50):
                uid = await conn.fetchval("""WITH allocated AS (
                    SELECT nextval(pg_get_serial_sequence('users','id')) AS id
                )
                INSERT INTO users (id,telegram_id,username,display_name,role_id,member_code)
                SELECT id,$1,$2,$3,$4,$5::text || '-' || lpad(id::text,GREATEST(4,length(id::text)),'0')
                FROM allocated
                ON CONFLICT DO NOTHING RETURNING id""", user.id, user.username,
                    (user.full_name or user.first_name or "Member")[:64],role_id,settings.member_id_prefix)
                if uid is not None:
                    break
                # An imported/custom historical member code or stale sequence
                # may collide. Do not overwrite existing profiles or codes.
                existing=await conn.fetchrow("SELECT id, member_code FROM users WHERE telegram_id=$1",user.id)
                if existing:
                    if activate:
                        await conn.execute("""INSERT INTO memberships(user_id,status) VALUES($1,'Active')
                            ON CONFLICT(user_id) DO UPDATE SET status='Active', updated_at=NOW()
                            WHERE memberships.status IN ('Left','Inactive')""",existing["id"])
                    return existing["member_code"],False
            else:
                raise RuntimeError("Member ID allocation exhausted")
            code = f"{settings.member_id_prefix}-{uid:04d}"
            await conn.execute("INSERT INTO memberships (user_id,status) VALUES($1,'Active')",uid)
            return code, True

async def sync_membership(telegram_id, status):
    async with db.POOL.acquire() as conn:
        await conn.execute("""UPDATE memberships m SET status=$2,updated_at=NOW()
            FROM users u WHERE u.id=m.user_id AND u.telegram_id=$1
            AND (m.status != 'Banned' OR $2='Banned')""",telegram_id,status)
