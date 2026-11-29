import html
from datetime import datetime, timedelta, timezone
from telegram import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from bot import database as db
from bot.config import settings
from bot.utils.permissions import (
    ROLE_LEVELS,
    get_member_record,
    log_moderation_action,
    require_role,
    resolve_target_member,
)

DYNAMIC_CONFIG_DEFAULTS: dict[str, str] = {
    "filter_enabled": "on",
    "filter_min_level": "1",
    "filter_auto_delete": "on",
    "filter_notify_admin": "on",
    "anti_link": "on",
    "verification_gate": "on",
    "auto_daily": "on",
    "auto_backup": "on",
    "inactive_days_limit": "14",
}


async def get_dynamic_setting(conn, key: str) -> str:
    default_val = DYNAMIC_CONFIG_DEFAULTS.get(key, "")
    val = await conn.fetchval("SELECT value FROM bot_settings WHERE key = $1", key)
    return val if val is not None else default_val


async def set_dynamic_setting(conn, key: str, value: str) -> None:
    await conn.execute(
        """
        INSERT INTO bot_settings (key, value, updated_at)
        VALUES ($1, $2, NOW())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
        """,
        key,
        value,
    )


def _build_main_dashboard_keyboard() -> InlineKeyboardMarkup:
    keyboard = [
        [
            InlineKeyboardButton("👥 Member & Fix Typo", callback_data="dash:members"),
            InlineKeyboardButton("👑 Staff & Tambah Admin", callback_data="dash:staff"),
        ],
        [
            InlineKeyboardButton("🛡 Moderasi & Report", callback_data="dash:mod_center"),
            InlineKeyboardButton("🚫 Filter Kata Terlarang", callback_data="dash:filter_center"),
        ],
        [
            InlineKeyboardButton("⚠️ Daftar Warning", callback_data="dash:warnings"),
            InlineKeyboardButton("📅 Manajemen Event", callback_data="dash:events"),
        ],
        [
            InlineKeyboardButton("📢 Pengumuman & DM", callback_data="dash:announcements"),
            InlineKeyboardButton("📊 Statistik Circle", callback_data="dash:analytics"),
        ],
        [
            InlineKeyboardButton("⚙️ Otomasi & Pengaturan", callback_data="dash:config"),
            InlineKeyboardButton("📜 Log Aktivitas", callback_data="dash:logs"),
        ],
        [
            InlineKeyboardButton("📚 Kamus & Panduan Admin", callback_data="dash:dictionary"),
            InlineKeyboardButton("🏠 Menu Member", callback_data="mem:home"),
        ],
        [
            InlineKeyboardButton("✖ Tutup Panel", callback_data="dash:close"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def _back_keyboard(extra_buttons: list[list[InlineKeyboardButton]] | None = None) -> InlineKeyboardMarkup:
    rows = extra_buttons[:] if extra_buttons else []
    rows.append([InlineKeyboardButton("« Kembali ke Panel Admin", callback_data="dash:home")])
    return InlineKeyboardMarkup(rows)


async def _is_authorized_staff(tg_user_id: int) -> bool:
    if tg_user_id == settings.owner_id:
        return True
    record = await get_member_record(tg_user_id)
    if not record:
        return False
    return (record["hierarchy_level"] or 6) <= 5


@require_role("Moderator")
async def dashboard_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return

    member = context.user_data["member"]
    scope = "Private Chat (PC)" if update.effective_chat and update.effective_chat.type == "private" else "Group"
    text = (
        f"<b>{settings.circle_name} • CONTROL PANEL</b>\n\n"
        f"• Operator: <code>{member['member_code']}</code> ({html.escape(member['role_name'])})\n"
        f"• Mode: <b>{scope}</b>\n\n"
        "Pilih menu pengelolaan di bawah ini:"
    )
    await update.message.reply_text(
        text,
        reply_markup=_build_main_dashboard_keyboard(),
        parse_mode="HTML",
    )


async def dashboard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.from_user or not query.data:
        return

    if not await _is_authorized_staff(query.from_user.id):
        await query.answer("Akses ditolak: Khusus jajaran Staff.", show_alert=True)
        return

    action = query.data
    if action == "dash:close":
        context.user_data.pop("admin_awaiting", None)
        await query.answer("Panel ditutup.")
        await query.delete_message()
        return

    if action == "dash:cancel_input":
        context.user_data.pop("admin_awaiting", None)
        await query.answer("Input dibatalkan.")
        action = "dash:home"

    if action == "dash:home":
        await query.answer()
        record = await get_member_record(query.from_user.id)
        code = record["member_code"] if record else f"{settings.member_id_prefix}-0001"
        role = record["role_name"] if record else "Founder"
        text = (
            f"<b>{settings.circle_name} • CONTROL PANEL</b>\n\n"
            f"• Operator: <code>{code}</code> ({html.escape(role)})\n\n"
            "Pilih menu pengelolaan di bawah ini:"
        )
        if query.message and query.message.photo:
            await query.message.reply_text(text, reply_markup=_build_main_dashboard_keyboard(), parse_mode="HTML")
        else:
            await query.edit_message_text(text, reply_markup=_build_main_dashboard_keyboard(), parse_mode="HTML")
        return

    if db.POOL is None:
        await query.answer("Database tidak terhubung.", show_alert=True)
        return

    async with db.POOL.acquire() as conn:
        # ======================================================================
        # 01. MEMBER MANAGEMENT + FIX TYPO PROFILE
        # ======================================================================
        if action == "dash:members":
            await query.answer()
            counts = await conn.fetch(
                """
                SELECT COALESCE(m.status, 'Active') AS status, COUNT(*) AS total
                FROM users u
                LEFT JOIN memberships m ON m.user_id = u.id
                GROUP BY COALESCE(m.status, 'Active')
                """
            )
            recent = await conn.fetch(
                "SELECT member_code, display_name FROM users ORDER BY id DESC LIMIT 6"
            )
            stat_lines = [f"• {r['status']}: <b>{r['total']}</b>" for r in counts] or ["• Belum ada data"]
            recent_lines = [
                f"• <code>{r['member_code']}</code> — {html.escape(r['display_name'])}" for r in recent
            ]
            buttons = [
                [
                    InlineKeyboardButton("✏️ Fix Typo Nama Member", callback_data="dash:fix_name_prompt"),
                    InlineKeyboardButton("📝 Fix Typo Bio Member", callback_data="dash:fix_bio_prompt"),
                ]
            ]
            text = (
                f"<b>👥 MANAJEMEN ANGGOTA</b>\n\n"
                f"<b>Ringkasan Status:</b>\n" + "\n".join(stat_lines) + "\n\n"
                f"<b>Anggota Terbaru:</b>\n" + "\n".join(recent_lines) + "\n\n"
                f"Klik tombol di bawah untuk memperbaiki nama/bio anggota yang salah ketik (typo):"
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(buttons), parse_mode="HTML")

        elif action in ("dash:fix_name_prompt", "dash:fix_bio_prompt"):
            field_type = "name" if action == "dash:fix_name_prompt" else "bio"
            label_indo = "NAMA TAMPILAN" if field_type == "name" else "BIO PROFIL"
            context.user_data["admin_awaiting"] = f"fix_{field_type}"
            await query.answer()
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="dash:cancel_input")]])
            await query.edit_message_text(
                f"<b>✏️ PERBAIKI TYPO {label_indo}</b>\n\n"
                f"Kirim pesan dengan format:\n"
                f"<code>{settings.member_id_prefix}-0001 | Isi {label_indo.title()} Baru</code>\n\n"
                f"Contoh:\n"
                f"<code>{settings.member_id_prefix}-0002 | {'Damian Vance' if field_type == 'name' else 'Anggota aktif divisi utama.'}</code>",
                reply_markup=kb,
                parse_mode="HTML",
            )

        # ======================================================================
        # 02. STAFF MANAGEMENT, TAMBAH ADMIN & SET ROLE VIA TOMBOL
        # ======================================================================
        elif action == "dash:staff":
            await query.answer()
            rows = await conn.fetch(
                """
                SELECT u.member_code, u.display_name, r.name AS role_name
                FROM users u
                JOIN roles r ON u.role_id = r.id
                WHERE r.hierarchy_level <= 5
                ORDER BY r.hierarchy_level ASC, u.id ASC
                """
            )
            staff_lines = [
                f"• <b>{html.escape(r['role_name'])}</b>: <code>{r['member_code']}</code> {html.escape(r['display_name'])}"
                for r in rows
            ] or ["• Belum ada staff terdaftar."]

            buttons = [
                [
                    InlineKeyboardButton("➕ Tambah Admin / Ubah Role", callback_data="dash:pick_role_user"),
                ]
            ]
            text = (
                f"<b>👑 JAJARAN STAFF &amp; ADMIN</b>\n\n"
                + "\n".join(staff_lines)
                + "\n\nKlik tombol di bawah untuk mengangkat admin baru atau mengganti jabatan anggota:"
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(buttons), parse_mode="HTML")

        elif action == "dash:pick_role_user":
            await query.answer()
            members_rows = await conn.fetch(
                """
                SELECT u.id, u.member_code, u.display_name, r.name AS role_name
                FROM users u
                JOIN roles r ON u.role_id = r.id
                WHERE u.telegram_id != $1
                ORDER BY u.id ASC
                LIMIT 16
                """,
                settings.owner_id,
            )
            if not members_rows:
                await query.edit_message_text(
                    "Belum ada anggota lain yang terdaftar untuk diatur jabatannya.",
                    reply_markup=_back_keyboard(),
                    parse_mode="HTML",
                )
                return

            user_buttons: list[list[InlineKeyboardButton]] = []
            for m in members_rows:
                user_buttons.append(
                    [
                        InlineKeyboardButton(
                            f"{m['member_code']} • {m['display_name']} ({m['role_name']})",
                            callback_data=f"dash:select_role:{m['id']}",
                        )
                    ]
                )
            await query.edit_message_text(
                "<b>👑 PILIH ANGGOTA UNTUK ATUR JABATAN</b>\n\n"
                "Klik salah satu anggota di bawah ini:",
                reply_markup=_back_keyboard(user_buttons),
                parse_mode="HTML",
            )

        elif action.startswith("dash:select_role:"):
            await query.answer()
            target_db_id = int(action.split(":")[-1])
            target_row = await conn.fetchrow(
                """
                SELECT u.id, u.member_code, u.display_name, r.name AS role_name
                FROM users u
                JOIN roles r ON u.role_id = r.id
                WHERE u.id = $1
                """,
                target_db_id,
            )
            if not target_row:
                await query.edit_message_text("Anggota tidak ditemukan.", reply_markup=_back_keyboard())
                return

            assignable_roles = [
                "Co-Founder",
                "Head Administrator",
                "Administrator",
                "Moderator",
                "Member",
            ]
            role_buttons = [
                [
                    InlineKeyboardButton(
                        f"{'● ' if target_row['role_name'] == rname else ''}{rname}",
                        callback_data=f"dash:apply_role:{target_db_id}:{rname}",
                    )
                ]
                for rname in assignable_roles
            ]
            await query.edit_message_text(
                f"<b>👑 TETAPKAN JABATAN BARU</b>\n\n"
                f"• Target: <code>{target_row['member_code']}</code> (<b>{html.escape(target_row['display_name'])}</b>)\n"
                f"• Jabatan Saat Ini: <b>{html.escape(target_row['role_name'])}</b>\n\n"
                "Pilih jabatan baru di bawah ini:",
                reply_markup=_back_keyboard(role_buttons),
                parse_mode="HTML",
            )

        elif action.startswith("dash:apply_role:"):
            parts = action.split(":", 3)
            target_db_id = int(parts[2])
            new_role = parts[3]

            actor = query.from_user
            actor_rec = await get_member_record(actor.id)
            actor_lvl = 1 if actor.id == settings.owner_id else (actor_rec["hierarchy_level"] if actor_rec else 6)
            target_lvl = ROLE_LEVELS.get(new_role, 6)

            if actor_lvl >= target_lvl and actor.id != settings.owner_id:
                await query.answer("Jabatan lu tidak cukup tinggi untuk menetapkan role ini.", show_alert=True)
                return

            target_row = await conn.fetchrow(
                "SELECT telegram_id, member_code, display_name FROM users WHERE id = $1",
                target_db_id,
            )
            if not target_row or target_row["telegram_id"] == settings.owner_id:
                await query.answer("Target tidak valid.", show_alert=True)
                return

            await conn.execute(
                "UPDATE users SET role_id = (SELECT id FROM roles WHERE name = $1) WHERE id = $2",
                new_role,
                target_db_id,
            )
            await log_moderation_action(
                context,
                actor,
                "ROLE_UPDATED_VIA_BUTTON",
                target_tg_id=target_row["telegram_id"],
                details=f"{target_row['member_code']} -> {new_role}",
            )
            await query.answer(f"Jabatan diubah menjadi {new_role}!")
            await query.edit_message_text(
                f"<b>✅ JABATAN BERHASIL DIPERBARUI</b>\n\n"
                f"• Anggota: <code>{target_row['member_code']}</code> (<b>{html.escape(target_row['display_name'])}</b>)\n"
                f"• Jabatan Baru: <b>{html.escape(new_role)}</b>",
                reply_markup=_back_keyboard(),
                parse_mode="HTML",
            )

        # ======================================================================
        # 03. MODERATION & REPORT RESOLUTION
        # ======================================================================
        elif action == "dash:mod_center" or action.startswith("dash:rep_"):
            if action.startswith("dash:rep_"):
                cmd_part, rep_id_str = action.split(":", 2)[1:]
                rep_id = int(rep_id_str)
                rep_row = await conn.fetchrow(
                    "SELECT id, reported_id, reason, status FROM reports WHERE id = $1",
                    rep_id,
                )
                if not rep_row or rep_row["status"] != "Open":
                    await query.answer("Laporan sudah ditangani sebelumnya.", show_alert=True)
                else:
                    target_rec = await get_member_record(rep_row["reported_id"])
                    if cmd_part == "rep_warn" and target_rec:
                        await conn.execute(
                            """
                            INSERT INTO warnings (user_id, issued_by, category, level, reason)
                            VALUES ($1, $2, 'Report Resolution', 2, $3)
                            """,
                            target_rec["id"],
                            query.from_user.id,
                            f"[Report #{rep_id}] {rep_row['reason']}",
                        )
                        await conn.execute(
                            "UPDATE reports SET status = 'Resolved (Warned)', resolved_by = $1 WHERE id = $2",
                            query.from_user.id,
                            rep_id,
                        )
                        await log_moderation_action(
                            context,
                            query.from_user,
                            f"REPORT_WARN #{rep_id}",
                            target_tg_id=rep_row["reported_id"],
                            details=rep_row["reason"],
                        )
                        await query.answer(f"Report #{rep_id}: Warning diberikan.", show_alert=True)

                    elif cmd_part == "rep_mute":
                        until = datetime.now(timezone.utc) + timedelta(minutes=settings.default_mute_minutes)
                        try:
                            await context.bot.restrict_chat_member(
                                chat_id=settings.main_group_id,
                                user_id=rep_row["reported_id"],
                                permissions=ChatPermissions(can_send_messages=False),
                                until_date=until,
                            )
                        except Exception:
                            pass
                        if target_rec:
                            await conn.execute(
                                "UPDATE memberships SET status = 'Restricted', updated_by = $1, updated_at = NOW() WHERE user_id = $2",
                                query.from_user.id,
                                target_rec["id"],
                            )
                        await conn.execute(
                            "UPDATE reports SET status = 'Resolved (Muted)', resolved_by = $1 WHERE id = $2",
                            query.from_user.id,
                            rep_id,
                        )
                        await log_moderation_action(
                            context,
                            query.from_user,
                            f"REPORT_MUTE #{rep_id}",
                            target_tg_id=rep_row["reported_id"],
                            details=f"Mute {settings.default_mute_minutes}m | {rep_row['reason']}",
                        )
                        await query.answer(f"Report #{rep_id}: Target di-mute {settings.default_mute_minutes}m.", show_alert=True)

                    else:
                        await conn.execute(
                            "UPDATE reports SET status = 'Dismissed', resolved_by = $1 WHERE id = $2",
                            query.from_user.id,
                            rep_id,
                        )
                        await log_moderation_action(
                            context,
                            query.from_user,
                            f"REPORT_DISMISSED #{rep_id}",
                            target_tg_id=rep_row["reported_id"],
                        )
                        await query.answer(f"Report #{rep_id} ditutup.", show_alert=True)
            else:
                await query.answer()

            open_reports = await conn.fetchval("SELECT COUNT(*) FROM reports WHERE status = 'Open'")
            restricted_cnt = await conn.fetchval(
                "SELECT COUNT(*) FROM memberships WHERE status IN ('Restricted', 'Banned')"
            )
            recent_reports = await conn.fetch(
                "SELECT id, reported_id, reason FROM reports WHERE status = 'Open' ORDER BY created_at ASC LIMIT 3"
            )
            rep_lines = []
            action_buttons: list[list[InlineKeyboardButton]] = []
            for r in recent_reports:
                rep_lines.append(
                    f"• Report <b>#{r['id']}</b> (Target <code>{r['reported_id']}</code>): "
                    f"{html.escape(r['reason'][:65])}"
                )
                action_buttons.append(
                    [
                        InlineKeyboardButton(f"⚠️ Warn #{r['id']}", callback_data=f"dash:rep_warn:{r['id']}"),
                        InlineKeyboardButton(f"🔇 Mute #{r['id']}", callback_data=f"dash:rep_mute:{r['id']}"),
                        InlineKeyboardButton(f"✖ Tutup #{r['id']}", callback_data=f"dash:rep_dismiss:{r['id']}"),
                    ]
                )
            if not rep_lines:
                rep_lines = ["• Tidak ada laporan terbuka saat ini."]

            text = (
                f"<b>🛡 PUSAT MODERASI &amp; LAPORAN</b>\n\n"
                f"• Laporan Terbuka: <b>{open_reports}</b>\n"
                f"• Member Restricted / Banned: <b>{restricted_cnt}</b>\n\n"
                f"<b>Daftar Laporan Masuk:</b>\n" + "\n".join(rep_lines)
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(action_buttons), parse_mode="HTML")

        # ======================================================================
        # 04. FORBIDDEN WORDS FILTER
        # ======================================================================
        elif action in (
            "dash:filter_center",
            "dash:toggle_filter",
            "dash:toggle_antilink",
            "dash:toggle_autodel",
        ) or action.startswith("dash:set_lvl:"):
            if action == "dash:toggle_filter":
                cur = await get_dynamic_setting(conn, "filter_enabled")
                nxt = "off" if cur == "on" else "on"
                await set_dynamic_setting(conn, "filter_enabled", nxt)
                await query.answer(f"Filter: {nxt.upper()}")
            elif action == "dash:toggle_antilink":
                cur = await get_dynamic_setting(conn, "anti_link")
                nxt = "off" if cur == "on" else "on"
                await set_dynamic_setting(conn, "anti_link", nxt)
                await query.answer(f"Anti-Link: {nxt.upper()}")
            elif action == "dash:toggle_autodel":
                cur = await get_dynamic_setting(conn, "filter_auto_delete")
                nxt = "off" if cur == "on" else "on"
                await set_dynamic_setting(conn, "filter_auto_delete", nxt)
                await query.answer(f"Auto-Delete: {nxt.upper()}")
            elif action.startswith("dash:set_lvl:"):
                lvl = action.split(":")[-1]
                if lvl in ("1", "2", "3", "4"):
                    await set_dynamic_setting(conn, "filter_min_level", lvl)
                    await query.answer(f"Sensitivitas diubah ke Level {lvl}")
            else:
                await query.answer()

            f_state = await get_dynamic_setting(conn, "filter_enabled")
            al_state = await get_dynamic_setting(conn, "anti_link")
            ad_state = await get_dynamic_setting(conn, "filter_auto_delete")
            min_lvl = await get_dynamic_setting(conn, "filter_min_level")
            total_words = await conn.fetchval("SELECT COUNT(*) FROM forbidden_words")

            lvl_buttons = [
                InlineKeyboardButton(
                    f"{'● ' if min_lvl == str(i) else ''}Level {i}",
                    callback_data=f"dash:set_lvl:{i}",
                )
                for i in range(1, 5)
            ]
            buttons = [
                [
                    InlineKeyboardButton(f"Filter: {f_state.upper()}", callback_data="dash:toggle_filter"),
                    InlineKeyboardButton(f"Anti-Link: {al_state.upper()}", callback_data="dash:toggle_antilink"),
                    InlineKeyboardButton(f"Auto-Del: {ad_state.upper()}", callback_data="dash:toggle_autodel"),
                ],
                lvl_buttons,
            ]
            text = (
                f"<b>🚫 FILTER KATA TERLARANG</b>\n\n"
                f"• Status Filter: <b>{f_state.upper()}</b>\n"
                f"• Anti-Link Guard: <b>{al_state.upper()}</b>\n"
                f"• Auto-Delete Pelanggaran: <b>{ad_state.upper()}</b>\n"
                f"• Sensitivitas Minimum: <b>Level {min_lvl}</b>\n"
                f"• Total Kata Terdaftar: <b>{total_words}</b>\n\n"
                f"<i>Tambah kata massal: /importwords | Tambah satuan: /addword</i>"
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(buttons), parse_mode="HTML")

        # ======================================================================
        # 05. WARNING MANAGEMENT
        # ======================================================================
        elif action == "dash:warnings":
            await query.answer()
            rows = await conn.fetch(
                """
                SELECT u.member_code, u.display_name, COUNT(w.id) AS warn_cnt
                FROM warnings w
                JOIN users u ON w.user_id = u.id
                WHERE w.active = TRUE
                GROUP BY u.member_code, u.display_name
                ORDER BY warn_cnt DESC
                LIMIT 10
                """
            )
            warn_lines = [
                f"• <code>{r['member_code']}</code> {html.escape(r['display_name'])} — "
                f"<b>{r['warn_cnt']}/{settings.max_warnings}</b>"
                for r in rows
            ] or ["• Tidak ada anggota dengan warning aktif."]

            text = (
                f"<b>⚠️ DAFTAR WARNING AKTIF</b>\n\n"
                f"Batas Maksimal: <b>{settings.max_warnings} warning</b>\n\n"
                + "\n".join(warn_lines)
                + "\n\n<i>Gunakan /warn [target] atau /unwarn [target].</i>"
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(), parse_mode="HTML")

        # ======================================================================
        # 06. EVENT MANAGEMENT
        # ======================================================================
        elif action == "dash:events":
            await query.answer()
            rows = await conn.fetch(
                """
                SELECT e.id, e.title, COUNT(a.id) AS hadir
                FROM events e
                LEFT JOIN attendance a ON a.event_id = e.id
                GROUP BY e.id, e.title
                ORDER BY e.event_time DESC
                LIMIT 6
                """
            )
            ev_lines = [
                f"• <b>#{r['id']}</b> {html.escape(r['title'])} — Hadir: <b>{r['hadir']}</b>"
                for r in rows
            ] or ["• Belum ada agenda event."]

            text = (
                f"<b>📅 MANAJEMEN EVENT</b>\n\n"
                + "\n".join(ev_lines)
                + "\n\n<i>Buat event: /event YYYY-MM-DD HH:MM | Judul | Deskripsi</i>"
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(), parse_mode="HTML")

        # ======================================================================
        # 07. ANNOUNCEMENT CENTER
        # ======================================================================
        elif action == "dash:announcements":
            await query.answer()
            rows = await conn.fetch("SELECT id, title, created_at FROM announcements ORDER BY id DESC LIMIT 5")
            ann_lines = [
                f"• <b>#{r['id']}</b> [{r['created_at'].strftime('%d/%m')}] {html.escape(r['title'])}"
                for r in rows
            ] or ["• Belum ada pengumuman."]

            text = (
                f"<b>📢 PUSAT PENGUMUMAN</b>\n\n"
                + "\n".join(ann_lines)
                + "\n\n<i>Kirim ke grup: /announcement Judul | Isi</i>\n"
                f"<i>Kirim DM massal: /broadcast Isi Pesan</i>"
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(), parse_mode="HTML")

        # ======================================================================
        # 08. ANALYTICS
        # ======================================================================
        elif action == "dash:analytics":
            await query.answer()
            total_users = await conn.fetchval("SELECT COUNT(*) FROM users")
            total_msgs = await conn.fetchval("SELECT COALESCE(SUM(message_count), 0) FROM users")
            total_chars = await conn.fetchval("SELECT COUNT(*) FROM characters")
            total_fc = await conn.fetchval("SELECT COUNT(*) FROM faceclaims")

            text = (
                f"<b>📊 STATISTIK CIRCLE</b>\n\n"
                f"• Total Member: <b>{total_users}</b>\n"
                f"• Total Pesan Tercatat: <b>{total_msgs:,}</b>\n"
                f"• Karakter RP Terdaftar: <b>{total_chars}</b>\n"
                f"• Face Claim Terkunci: <b>{total_fc}</b>"
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(), parse_mode="HTML")

        # ======================================================================
        # 09. BOT CONTROL & AUTOMATION
        # ======================================================================
        elif action in (
            "dash:config",
            "dash:toggle_vgate",
            "dash:toggle_autodaily",
            "dash:toggle_autobackup",
        ):
            toggle_map = {
                "dash:toggle_vgate": ("verification_gate", "Verification Gate"),
                "dash:toggle_autodaily": ("auto_daily", "Auto Daily Briefing"),
                "dash:toggle_autobackup": ("auto_backup", "Auto Weekly Backup"),
            }
            if action in toggle_map:
                cfg_key, label = toggle_map[action]
                cur = await get_dynamic_setting(conn, cfg_key)
                nxt = "off" if cur == "on" else "on"
                await set_dynamic_setting(conn, cfg_key, nxt)
                await query.answer(f"{label}: {nxt.upper()}")
            else:
                await query.answer()

            vg_state = await get_dynamic_setting(conn, "verification_gate")
            ad_state = await get_dynamic_setting(conn, "auto_daily")
            ab_state = await get_dynamic_setting(conn, "auto_backup")
            inact_days = await get_dynamic_setting(conn, "inactive_days_limit")

            buttons = [
                [InlineKeyboardButton(f"Verification Gate: {vg_state.upper()}", callback_data="dash:toggle_vgate")],
                [
                    InlineKeyboardButton(f"Auto-Daily: {ad_state.upper()}", callback_data="dash:toggle_autodaily"),
                    InlineKeyboardButton(f"Auto-Backup: {ab_state.upper()}", callback_data="dash:toggle_autobackup"),
                ],
            ]
            text = (
                f"<b>⚙️ OTOMASI &amp; PENGATURAN SISTEM</b>\n\n"
                f"• Verification Gate: <b>{vg_state.upper()}</b>\n"
                f"• Auto Daily Briefing (08:00): <b>{ad_state.upper()}</b>\n"
                f"• Auto Weekly Backup (Minggu): <b>{ab_state.upper()}</b>\n"
                f"• Batas Hari Inaktif: <b>{inact_days} hari</b>\n"
                f"• Zona Waktu: <code>{settings.timezone}</code>\n\n"
                f"<i>Ubah angka/teks: /setconfig inactive_days_limit 7</i>"
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(buttons), parse_mode="HTML")

        # ======================================================================
        # 10. SYSTEM LOGS
        # ======================================================================
        elif action == "dash:logs":
            await query.answer()
            rows = await conn.fetch(
                """
                SELECT action, actor_telegram_id, details, created_at
                FROM moderation_logs
                ORDER BY created_at DESC
                LIMIT 8
                """
            )
            log_lines = [
                f"• [{r['created_at'].strftime('%d/%m %H:%M')}] <b>{r['action']}</b>\n"
                f"  <i>{html.escape((r['details'] or '-')[:70])}</i>"
                for r in rows
            ] or ["• Belum ada log aktivitas."]

            text = f"<b>📜 LOG AUDIT SISTEM</b>\n\n" + "\n".join(log_lines)
            await query.edit_message_text(text, reply_markup=_back_keyboard(), parse_mode="HTML")

        # ======================================================================
        # 11. KAMUS & PANDUAN ADMIN
        # ======================================================================
        elif action == "dash:dictionary":
            await query.answer()
            text = (
                f"<b>📚 KAMUS &amp; PANDUAN SISTEM {settings.circle_name}</b>\n\n"
                "<b>1. Hierarki Jabatan (Role):</b>\n"
                "• <b>Founder</b> — Pemilik penuh sistem (LEVEL 1).\n"
                "• <b>Co-Founder &amp; Head Admin</b> — Kendali penuh staff, backup, &amp; aturan (LEVEL 2–3).\n"
                "• <b>Administrator</b> — Kelola filter kata, event, announcement, ban/kick (LEVEL 4).\n"
                "• <b>Moderator</b> — Warn, mute, purge pesan, &amp; tangani report (LEVEL 5).\n"
                "• <b>Member</b> — Anggota resmi dengan VIP Card (LEVEL 6).\n\n"
                "<b>2. Level Filter Kata Terlarang:</b>\n"
                "• <b>Level 1 (Mild)</b> — Teguran verbal tanpa hapus pesan.\n"
                "• <b>Level 2 (Moderate)</b> — Pesan dihapus + 1 Warning.\n"
                "• <b>Level 3 (Severe)</b> — Pesan dihapus + Warning + Laporan ke Log.\n"
                "• <b>Level 4 (Critical)</b> — Pesan dihapus + Warning + Mute otomatis.\n\n"
                "<b>3. Istilah Fitur Utama:</b>\n"
                "• <b>Verification Gate</b> — Mengunci anggota baru hingga menekan tombol verifikasi.\n"
                "• <b>Face Claim (FC)</b> — Klaim visual karakter RP agar tidak kembar antar anggota.\n"
                "• <b>Fix Typo Profile</b> — Perbaikan nama/bio anggota oleh admin jika salah ketik."
            )
            await query.edit_message_text(text, reply_markup=_back_keyboard(), parse_mode="HTML")


async def handle_admin_interactive_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Menangkap input teks admin saat memperbaiki typo nama/bio anggota lewat tombol."""
    if not update.message or not update.effective_user or not update.message.text:
        return
    if db.POOL is None:
        return

    mode = context.user_data.get("admin_awaiting")
    if mode not in ("fix_name", "fix_bio"):
        return

    if not await _is_authorized_staff(update.effective_user.id):
        context.user_data.pop("admin_awaiting", None)
        return

    raw = update.message.text.strip()
    if "|" not in raw:
        await update.message.reply_text(
            f"Format harus pakai pemisah <code>|</code>.\nContoh: <code>{settings.member_id_prefix}-0002 | Teks Baru</code>",
            parse_mode="HTML",
        )
        return

    target_token, new_value = [p.strip() for p in raw.split("|", 1)]
    target = await resolve_target_member(update, [target_token])
    if not target:
        await update.message.reply_text(
            f"Anggota <code>{html.escape(target_token)}</code> tidak ditemukan. Kirim ulang dengan Member ID atau @username yang valid:",
            parse_mode="HTML",
        )
        return

    if mode == "fix_name":
        if not new_value or len(new_value) > 64:
            await update.message.reply_text("Nama baru harus 1–64 karakter. Kirim ulang:")
            return
        async with db.POOL.acquire() as conn:
            await conn.execute("UPDATE users SET display_name = $1 WHERE id = $2", new_value, target["id"])
        field_label = "Display Name"
    else:
        if not new_value or len(new_value) > 250:
            await update.message.reply_text("Bio baru harus 1–250 karakter. Kirim ulang:")
            return
        async with db.POOL.acquire() as conn:
            await conn.execute("UPDATE users SET bio = $1 WHERE id = $2", new_value, target["id"])
        field_label = "Bio"

    context.user_data.pop("admin_awaiting", None)
    await log_moderation_action(
        context,
        update.effective_user,
        "ADMIN_FIX_PROFILE_TYPO",
        target_tg_id=target["telegram_id"],
        details=f"{target['member_code']} ({field_label}) -> {new_value[:80]}",
    )
    await update.message.reply_text(
        f"<b>✅ PROFIL ANGGOTA DIPERBAIKI</b>\n\n"
        f"• Member ID: <code>{target['member_code']}</code>\n"
        f"• Bagian Diubah: <b>{field_label}</b>\n"
        f"• Nilai Baru: <b>{html.escape(new_value)}</b>",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("« Kembali ke Panel Admin", callback_data="dash:home")]]),
        parse_mode="HTML",
    )
