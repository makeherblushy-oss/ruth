import asyncpg
from bot.config import settings

POOL: asyncpg.Pool | None = None

DEFAULT_ROLES = [
    ("Founder", 1),
    ("Co-Founder", 2),
    ("Head Administrator", 3),
    ("Administrator", 4),
    ("Moderator", 5),
    ("Member", 6),
]

DEFAULT_FILTER_CATEGORIES = [
    ("Profanity", 1, "Kata kasar dan umpatan ringan"),
    ("Harassment", 2, "Pelecehan, penghinaan personal, dan bullying"),
    ("Spam & Promo", 3, "Promosi liar, link eksternal, dan penipuan"),
    ("Severe / NSFW", 4, "Konten berbahaya, SARA berat, dan NSFW ekstrem"),
]


async def init_db() -> None:
    global POOL
    if POOL is None:
        POOL = await asyncpg.create_pool(
            dsn=settings.database_url,
            min_size=1,
            max_size=10,
        )

    async with POOL.acquire() as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS roles (
                id SERIAL PRIMARY KEY,
                name VARCHAR(64) UNIQUE NOT NULL,
                hierarchy_level INT NOT NULL DEFAULT 6
            );

            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                telegram_id BIGINT UNIQUE NOT NULL,
                username VARCHAR(64),
                display_name VARCHAR(64) NOT NULL,
                member_code VARCHAR(32) UNIQUE,
                bio TEXT DEFAULT '-',
                role_id INT REFERENCES roles(id),
                message_count INT NOT NULL DEFAULT 0,
                joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_active TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS memberships (
                id SERIAL PRIMARY KEY,
                user_id INT UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                status VARCHAR(32) NOT NULL DEFAULT 'Active',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS warnings (
                id SERIAL PRIMARY KEY,
                user_id INT REFERENCES users(id) ON DELETE CASCADE,
                chat_id BIGINT,
                issued_by BIGINT,
                category VARCHAR(64) DEFAULT 'General',
                level INT NOT NULL DEFAULT 1,
                reason TEXT,
                active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS moderation_logs (
                id SERIAL PRIMARY KEY,
                chat_id BIGINT,
                actor_id BIGINT,
                target_id BIGINT,
                action VARCHAR(64) NOT NULL,
                details TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS reports (
                id SERIAL PRIMARY KEY,
                chat_id BIGINT,
                reporter_id BIGINT NOT NULL,
                reported_id BIGINT NOT NULL,
                reason TEXT NOT NULL,
                status VARCHAR(32) NOT NULL DEFAULT 'Open',
                resolved_by BIGINT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS filter_categories (
                id SERIAL PRIMARY KEY,
                name VARCHAR(64) UNIQUE NOT NULL,
                level INT NOT NULL DEFAULT 2,
                description TEXT
            );

            CREATE TABLE IF NOT EXISTS forbidden_words (
                id SERIAL PRIMARY KEY,
                word VARCHAR(128) UNIQUE NOT NULL,
                category_id INT REFERENCES filter_categories(id) ON DELETE SET NULL,
                level INT NOT NULL DEFAULT 2,
                added_by BIGINT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS filter_exemptions (
                id SERIAL PRIMARY KEY,
                target_type VARCHAR(16) NOT NULL DEFAULT 'user',
                target_id BIGINT NOT NULL DEFAULT 0,
                added_by BIGINT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS filter_logs (
                id SERIAL PRIMARY KEY,
                chat_id BIGINT,
                user_id BIGINT,
                word VARCHAR(128),
                action_taken VARCHAR(64),
                message_snippet TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS events (
                id SERIAL PRIMARY KEY,
                chat_id BIGINT,
                title VARCHAR(128) NOT NULL,
                description TEXT DEFAULT '-',
                event_time TIMESTAMPTZ NOT NULL,
                created_by INT REFERENCES users(id) ON DELETE SET NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS attendance (
                id SERIAL PRIMARY KEY,
                event_id INT REFERENCES events(id) ON DELETE CASCADE,
                user_id INT REFERENCES users(id) ON DELETE CASCADE,
                status VARCHAR(32) NOT NULL DEFAULT 'Present',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS characters (
                id SERIAL PRIMARY KEY,
                user_id INT UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                char_name VARCHAR(64) NOT NULL,
                bio TEXT DEFAULT '-',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS faceclaims (
                id SERIAL PRIMARY KEY,
                user_id INT UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                face_name VARCHAR(64) UNIQUE NOT NULL,
                claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS rp_scenes (
                id SERIAL PRIMARY KEY,
                chat_id BIGINT NOT NULL DEFAULT 0,
                title VARCHAR(128) NOT NULL,
                started_by BIGINT,
                status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
                transcript TEXT DEFAULT '',
                started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                ended_at TIMESTAMPTZ
            );

            CREATE TABLE IF NOT EXISTS announcements (
                id SERIAL PRIMARY KEY,
                chat_id BIGINT,
                title VARCHAR(128) NOT NULL,
                content TEXT NOT NULL,
                created_by INT REFERENCES users(id) ON DELETE SET NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id SERIAL PRIMARY KEY,
                chat_id BIGINT,
                event_type VARCHAR(64) NOT NULL,
                recipient_id BIGINT NOT NULL,
                payload TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS bot_settings (
                key VARCHAR(64) PRIMARY KEY,
                value TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            """
        )

        # Migrasi menyeluruh seluruh kolom pada semua tabel versi lama
        await conn.execute(
            """
            ALTER TABLE roles ADD COLUMN IF NOT EXISTS hierarchy_level INT NOT NULL DEFAULT 6;

            ALTER TABLE users ADD COLUMN IF NOT EXISTS username VARCHAR(64);
            ALTER TABLE users ADD COLUMN IF NOT EXISTS member_code VARCHAR(32);
            ALTER TABLE users ADD COLUMN IF NOT EXISTS bio TEXT DEFAULT '-';
            ALTER TABLE users ADD COLUMN IF NOT EXISTS role_id INT REFERENCES roles(id);
            ALTER TABLE users ADD COLUMN IF NOT EXISTS message_count INT NOT NULL DEFAULT 0;
            ALTER TABLE users ADD COLUMN IF NOT EXISTS joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
            ALTER TABLE users ADD COLUMN IF NOT EXISTS last_active TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE memberships ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'Active';
            ALTER TABLE memberships ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE warnings ADD COLUMN IF NOT EXISTS chat_id BIGINT;
            ALTER TABLE warnings ADD COLUMN IF NOT EXISTS issued_by BIGINT;
            ALTER TABLE warnings ADD COLUMN IF NOT EXISTS category VARCHAR(64) DEFAULT 'General';
            ALTER TABLE warnings ADD COLUMN IF NOT EXISTS level INT NOT NULL DEFAULT 1;
            ALTER TABLE warnings ADD COLUMN IF NOT EXISTS reason TEXT;
            ALTER TABLE warnings ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE;
            ALTER TABLE warnings ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE moderation_logs ADD COLUMN IF NOT EXISTS chat_id BIGINT;
            ALTER TABLE moderation_logs ADD COLUMN IF NOT EXISTS actor_id BIGINT;
            ALTER TABLE moderation_logs ADD COLUMN IF NOT EXISTS target_id BIGINT;
            ALTER TABLE moderation_logs ADD COLUMN IF NOT EXISTS details TEXT;
            ALTER TABLE moderation_logs ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE reports ADD COLUMN IF NOT EXISTS chat_id BIGINT;
            ALTER TABLE reports ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'Open';
            ALTER TABLE reports ADD COLUMN IF NOT EXISTS resolved_by BIGINT;
            ALTER TABLE reports ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE filter_categories ADD COLUMN IF NOT EXISTS level INT NOT NULL DEFAULT 2;
            ALTER TABLE filter_categories ADD COLUMN IF NOT EXISTS description TEXT;

            ALTER TABLE forbidden_words ADD COLUMN IF NOT EXISTS category_id INT REFERENCES filter_categories(id) ON DELETE SET NULL;
            ALTER TABLE forbidden_words ADD COLUMN IF NOT EXISTS level INT NOT NULL DEFAULT 2;
            ALTER TABLE forbidden_words ADD COLUMN IF NOT EXISTS added_by BIGINT;
            ALTER TABLE forbidden_words ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE filter_exemptions ADD COLUMN IF NOT EXISTS target_type VARCHAR(16) NOT NULL DEFAULT 'user';
            ALTER TABLE filter_exemptions ADD COLUMN IF NOT EXISTS target_id BIGINT NOT NULL DEFAULT 0;
            ALTER TABLE filter_exemptions ADD COLUMN IF NOT EXISTS added_by BIGINT;
            ALTER TABLE filter_exemptions ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE filter_logs ADD COLUMN IF NOT EXISTS chat_id BIGINT;
            ALTER TABLE filter_logs ADD COLUMN IF NOT EXISTS user_id BIGINT;
            ALTER TABLE filter_logs ADD COLUMN IF NOT EXISTS word VARCHAR(128);
            ALTER TABLE filter_logs ADD COLUMN IF NOT EXISTS action_taken VARCHAR(64);
            ALTER TABLE filter_logs ADD COLUMN IF NOT EXISTS message_snippet TEXT;
            ALTER TABLE filter_logs ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE events ADD COLUMN IF NOT EXISTS chat_id BIGINT;
            ALTER TABLE events ADD COLUMN IF NOT EXISTS description TEXT DEFAULT '-';
            ALTER TABLE events ADD COLUMN IF NOT EXISTS created_by INT REFERENCES users(id) ON DELETE SET NULL;
            ALTER TABLE events ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE attendance ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'Present';
            ALTER TABLE attendance ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE characters ADD COLUMN IF NOT EXISTS bio TEXT DEFAULT '-';
            ALTER TABLE characters ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE faceclaims ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE rp_scenes ADD COLUMN IF NOT EXISTS chat_id BIGINT NOT NULL DEFAULT 0;
            ALTER TABLE rp_scenes ADD COLUMN IF NOT EXISTS started_by BIGINT;
            ALTER TABLE rp_scenes ADD COLUMN IF NOT EXISTS status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE';
            ALTER TABLE rp_scenes ADD COLUMN IF NOT EXISTS transcript TEXT DEFAULT '';
            ALTER TABLE rp_scenes ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
            ALTER TABLE rp_scenes ADD COLUMN IF NOT EXISTS ended_at TIMESTAMPTZ;

            ALTER TABLE announcements ADD COLUMN IF NOT EXISTS chat_id BIGINT;
            ALTER TABLE announcements ADD COLUMN IF NOT EXISTS created_by INT REFERENCES users(id) ON DELETE SET NULL;
            ALTER TABLE announcements ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE notifications ADD COLUMN IF NOT EXISTS chat_id BIGINT;
            ALTER TABLE notifications ADD COLUMN IF NOT EXISTS payload TEXT;
            ALTER TABLE notifications ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

            ALTER TABLE bot_settings ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
            """
        )

        # Pembuatan UNIQUE INDEX satuan agar aman dan tidak crash saat startup
        unique_indexes = [
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_roles_name_uniq ON roles(name);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_telegram_id_uniq ON users(telegram_id);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_member_code_uniq ON users(member_code);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_memberships_user_id_uniq ON memberships(user_id);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_filter_categories_name_uniq ON filter_categories(name);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_forbidden_words_word_uniq ON forbidden_words(word);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_filter_exemptions_pair_uniq ON filter_exemptions(target_type, target_id);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_attendance_event_user_uniq ON attendance(event_id, user_id);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_characters_user_id_uniq ON characters(user_id);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_faceclaims_user_id_uniq ON faceclaims(user_id);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_faceclaims_face_name_uniq ON faceclaims(face_name);",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_bot_settings_key_uniq ON bot_settings(key);",
        ]
        for idx_sql in unique_indexes:
            try:
                await conn.execute(idx_sql)
            except Exception:
                pass

        for role_name, lvl in DEFAULT_ROLES:
            await conn.execute(
                """
                INSERT INTO roles (name, hierarchy_level)
                VALUES ($1, $2)
                ON CONFLICT (name) DO UPDATE SET hierarchy_level = EXCLUDED.hierarchy_level
                """,
                role_name,
                lvl,
            )

        for cat_name, cat_lvl, cat_desc in DEFAULT_FILTER_CATEGORIES:
            await conn.execute(
                """
                INSERT INTO filter_categories (name, level, description)
                VALUES ($1, $2, $3)
                ON CONFLICT (name) DO NOTHING
                """,
                cat_name,
                cat_lvl,
                cat_desc,
            )


async def close_db() -> None:
    global POOL
    if POOL is not None:
        await POOL.close()
        POOL = None
