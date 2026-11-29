import html
from datetime import datetime, timedelta, timezone
from telegram import CallbackQuery, ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from bot.config import settings
from bot.handlers.dashboard import back_keyboard, get_dynamic_setting, set_dynamic_setting
from bot.utils.group_sync import sync_telegram_group_admin
from bot.utils.permissions import ROLE_LEVELS, get_member_record, is_owner, log_moderation_action
from bot.utils.ui_helper import smart_render


async def dispatch_dashboard_section(
    query: CallbackQuery,
    context: ContextTypes.DEFAULT_TYPE,
    conn,
    action: str,
) -> None:
    if not query.from_user:
        return

    # 01. MEMBER & FIX TYPO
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
        recent = await conn.fetch("SELECT member_code, display_name FROM users ORDER BY id DESC LIMIT 6")
        stat_lines = [f"• {r['status']}: <b>{r['total']}</b>" for r in counts] or ["• Belum ada data"]
        recent_lines = [f"• <code>{r['member_code']}</code> {html.escape(r['display_name'])}" for r in recent]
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
            "Klik tombol di bawah untuk memperbaiki nama atau bio anggota yang typo:"
        )
        await smart_render(query, context, text, back_keyboard(buttons))

    elif action in ("dash:fix_name_prompt", "dash:fix_bio_prompt"):
        field_type = "name" if action == "dash:fix_name_prompt" else "bio"
        label_indo = "NAMA TAMPILAN" if field_type == "name" else "BIO PROFIL"
        context.user_data["admin_awaiting"] = f"fix_{field_type}"
        await query.answer()
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✖ Batal", callback_data="dash:cancel_input")]])
        contoh_val = "Damian Vance" if field_type == "name" else "Anggota aktif divisi utama."
        text = (
            f"<b>✏️ PERBAIKI TYPO {label_indo}</b>\n\n"
            f"Kirim pesan dengan format:\n"
            f"<code>{settings.member_id_prefix}-0002 | Isi {label_indo.title()} Baru</code>\n\n"
            f"Contoh:\n<code>{settings.member_id_prefix}-0002 | {contoh_val}</code>"
        )
        await smart_render(query, context, text, kb)

    # 02. STAFF & TAMBAH ADMIN / SET ROLE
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
        buttons = [[InlineKeyboardButton("➕ Tambah Admin / Ubah Role", callback_data="dash:pick_role_user")]]
        text = (
            f"<b>👑 JAJARAN STAFF &amp; ADMIN</b>\n\n"
            + "\n".join(staff_lines)
            + "\n\nKlik tombol di bawah untuk mengangkat Founder, Admin, atau mengganti jabatan:"
        )
        await smart_render(query, context, text, back_keyboard(buttons))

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
            await smart_render(
                query,
                context,
                "Belum ada anggota lain yang terdaftar. Minta anggota ketik /register terlebih dahulu.",
                back_keyboard(),
            )
            return

        user_buttons = [
            [
                InlineKeyboardButton(
                    f"{m['member_code']} • {m['display_name']} ({m['role_name']})",
                    callback_data=f"dash:select_role:{m['id']}",
                )
            ]
            for m in members_rows
        ]
        await smart_render(
            query,
            context,
            "<b>👑 PILIH ANGGOTA UNTUK ATUR JABATAN</b>\n\nKlik salah satu anggota di bawah ini:",
            back_keyboard(user_buttons),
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
            await smart_render(query, context, "Anggota tidak ditemukan.", back_keyboard())
            return

        assignable_roles = [
            "Founder",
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
        text = (
            f"<b>👑 TETAPKAN JABATAN BARU</b>\n\n"
            f"• Target: <code>{target_row['member_code']}</code> (<b>{html.escape(target_row['display_name'])}</b>)\n"
            f"• Jabatan Saat Ini: <b>{html.escape(target_row['role_name'])}</b>\n\n"
            "Pilih jabatan baru di bawah ini:"
        )
        await smart_render(query, context, text, back_keyboard(role_buttons))

    elif action.startswith("dash:apply_role:"):
        parts = action.split(":", 3)
        target_db_id = int(parts[2])
        new_role = parts[3]

        actor = query.from_user
        actor_rec = await get_member_record(actor.id)
        actor_lvl = 1 if is_owner(actor.id) else (actor_rec["hierarchy_level"] if actor_rec else 6)
        target_lvl = ROLE_LEVELS.get(new_role, 6)

        if actor_lvl >= target_lvl and not is_owner(actor.id):
            await query.answer("Jabatan lu tidak cukup tinggi untuk menetapkan role ini.", show_alert=True)
            return

        target_row = await conn.fetchrow(
            "SELECT telegram_id, member_code, display_name FROM users WHERE id = $1",
            target_db_id,
        )
        if not target_row or is_owner(target_row["telegram_id"]):
            await query.answer("Target tidak valid.", show_alert=True)
            return

        await conn.execute(
            "UPDATE users SET role_id = (SELECT id FROM roles WHERE name = $1) WHERE id = $2",
            new_role,
            target_db_id,
        )
        _, sync_note = await sync_telegram_group_admin(context, target_row["telegram_id"], new_role)

        await log_moderation_action(
            context,
            actor,
            "ROLE_UPDATED_VIA_BUTTON",
            target_tg_id=target_row["telegram_id"],
            details=f"{target_row['member_code']} -> {new_role} | {sync_note}",
        )
        await query.answer(f"Jabatan diubah menjadi {new_role}!")
        text = (
            f"<b>✅ JABATAN BERHASIL DIPERBARUI</b>\n\n"
            f"• Anggota: <code>{target_row['member_code']}</code> (<b>{html.escape(target_row['display_name'])}</b>)\n"
            f"• Jabatan Bot: <b>{html.escape(new_role)}</b>\n"
            f"• Status Grup: <i>{html.escape(sync_note)}</i>"
        )
        await smart_render(query, context, text, back_keyboard())

    # 03. MODERATION & REPORT RESOLUTION
    elif action == "dash:mod_center" or action.startswith("dash:rep_"):
        await _handle_mod_section(query, context, conn, action)

    # 04. FORBIDDEN WORDS FILTER
    elif action in ("dash:filter_center", "dash:toggle_filter", "dash:toggle_antilink", "dash:toggle_autodel") or action.startswith("dash:set_lvl:"):
        await _handle_filter_section(query, context, conn, action)

    # 05-11. WARNINGS, EVENTS, ANNOUNCEMENTS, ANALYTICS, CONFIG, LOGS, DICTIONARY
    else:
        await _handle_info_and_config_sections(query, context, conn, action)


async def _handle_mod_section(query: CallbackQuery, context: ContextTypes.DEFAULT_TYPE, conn, action: str) -> None:
    if action.startswith("dash:rep_") and query.from_user:
        cmd_part, rep_id_str = action.split(":", 2)[1:]
        rep_id = int(rep_id_str)
        rep_row = await conn.fetchrow("SELECT id, reported_id, reason, status FROM reports WHERE id = $1", rep_id)
        if not rep_row or rep_row["status"] != "Open":
            await query.answer("Laporan sudah ditangani sebelumnya.", show_alert=True)
        else:
            target_rec = await get_member_record(rep_row["reported_id"])
            if cmd_part == "rep_warn" and target_rec:
                await conn.execute(
                    "INSERT INTO warnings (user_id, issued_by, category, level, reason) VALUES ($1, $2, 'Report', 2, $3)",
                    target_rec["id"],
                    query.from_user.id,
                    f"[Report #{rep_id}] {rep_row['reason']}",
                )
                await conn.execute(
                    "UPDATE reports SET status = 'Resolved (Warned)', resolved_by = $1 WHERE id = $2",
                    query.from_user.id,
                    rep_id,
                )
                await log_moderation_action(context, query.from_user, f"REPORT_WARN #{rep_id}", target_tg_id=rep_row["reported_id"])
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
                await conn.execute(
                    "UPDATE reports SET status = 'Resolved (Muted)', resolved_by = $1 WHERE id = $2",
                    query.from_user.id,
                    rep_id,
                )
                await log_moderation_action(context, query.from_user, f"REPORT_MUTE #{rep_id}", target_tg_id=rep_row["reported_id"])
                await query.answer(f"Report #{rep_id}: Target di-mute {settings.default_mute_minutes}m.", show_alert=True)
            else:
                await conn.execute(
                    "UPDATE reports SET status = 'Dismissed', resolved_by = $1 WHERE id = $2",
                    query.from_user.id,
                    rep_id,
                )
                await query.answer(f"Report #{rep_id} ditutup.", show_alert=True)
    else:
        await query.answer()

    open_reports = await conn.fetchval("SELECT COUNT(*) FROM reports WHERE status = 'Open'")
    restricted_cnt = await conn.fetchval("SELECT COUNT(*) FROM memberships WHERE status IN ('Restricted', 'Banned')")
    recent_reports = await conn.fetch(
        "SELECT id, reported_id, reason FROM reports WHERE status = 'Open' ORDER BY created_at ASC LIMIT 3"
    )
    rep_lines = []
    action_buttons: list[list[InlineKeyboardButton]] = []
    for r in recent_reports:
        rep_lines.append(f"• Report <b>#{r['id']}</b> (Target <code>{r['reported_id']}</code>): {html.escape(r['reason'][:65])}")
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
    await smart_render(query, context, text, back_keyboard(action_buttons))


async def _handle_filter_section(query: CallbackQuery, context: ContextTypes.DEFAULT_TYPE, conn, action: str) -> None:
    if action == "dash:toggle_filter":
        nxt = "off" if await get_dynamic_setting(conn, "filter_enabled") == "on" else "on"
        await set_dynamic_setting(conn, "filter_enabled", nxt)
        await query.answer(f"Filter: {nxt.upper()}")
    elif action == "dash:toggle_antilink":
        nxt = "off" if await get_dynamic_setting(conn, "anti_link") == "on" else "on"
        await set_dynamic_setting(conn, "anti_link", nxt)
        await query.answer(f"Anti-Link: {nxt.upper()}")
    elif action == "dash:toggle_autodel":
        nxt = "off" if await get_dynamic_setting(conn, "filter_auto_delete") == "on" else "on"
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
        InlineKeyboardButton(f"{'● ' if min_lvl == str(i) else ''}Level {i}", callback_data=f"dash:set_lvl:{i}")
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
        "<i>Tambah massal: /importwords | Tambah satuan: /addword</i>"
    )
    await smart_render(query, context, text, back_keyboard(buttons))


async def _handle_info_and_config_sections(
    query: CallbackQuery,
    context: ContextTypes.DEFAULT_TYPE,
    conn,
    action: str,
) -> None:
    if action == "dash:warnings":
        await query.answer()
        rows = await conn.fetch(
            """
            SELECT u.member_code, u.display_name, COUNT(w.id) AS warn_cnt
            FROM warnings w JOIN users u ON w.user_id = u.id
            WHERE w.active = TRUE
            GROUP BY u.member_code, u.display_name ORDER BY warn_cnt DESC LIMIT 10
            """
        )
        lines = [
            f"• <code>{r['member_code']}</code> {html.escape(r['display_name'])} (<b>{r['warn_cnt']}/{settings.max_warnings}</b>)"
            for r in rows
        ] or ["• Tidak ada warning aktif."]
        await smart_render(query, context, f"<b>⚠️ DAFTAR WARNING AKTIF</b>\n\n" + "\n".join(lines), back_keyboard())

    elif action == "dash:events":
        await query.answer()
        rows = await conn.fetch(
            """
            SELECT e.id, e.title, COUNT(a.id) AS hadir
            FROM events e LEFT JOIN attendance a ON a.event_id = e.id
            GROUP BY e.id, e.title ORDER BY e.event_time DESC LIMIT 6
            """
        )
        lines = [f"• <b>#{r['id']}</b> {html.escape(r['title'])} (Hadir: <b>{r['hadir']}</b>)" for r in rows] or ["• Belum ada event."]
        text = f"<b>📅 MANAJEMEN EVENT</b>\n\n" + "\n".join(lines) + "\n\n<i>Buat: /event YYYY-MM-DD HH:MM | Judul | Deskripsi</i>"
        await smart_render(query, context, text, back_keyboard())

    elif action == "dash:announcements":
        await query.answer()
        rows = await conn.fetch("SELECT id, title, created_at FROM announcements ORDER BY id DESC LIMIT 5")
        lines = [f"• <b>#{r['id']}</b> [{r['created_at'].strftime('%d/%m')}] {html.escape(r['title'])}" for r in rows] or ["• Belum ada pengumuman."]
        text = f"<b>📢 PUSAT PENGUMUMAN</b>\n\n" + "\n".join(lines) + "\n\n<i>Grup: /announcement Judul | Isi\nDM Massal: /broadcast Isi</i>"
        await smart_render(query, context, text, back_keyboard())

    elif action == "dash:analytics":
        await query.answer()
        u_cnt = await conn.fetchval("SELECT COUNT(*) FROM users")
        m_cnt = await conn.fetchval("SELECT COALESCE(SUM(message_count), 0) FROM users")
        c_cnt = await conn.fetchval("SELECT COUNT(*) FROM characters")
        f_cnt = await conn.fetchval("SELECT COUNT(*) FROM faceclaims")
        text = (
            f"<b>📊 STATISTIK CIRCLE</b>\n\n"
            f"• Total Member: <b>{u_cnt}</b>\n"
            f"• Total Pesan Tercatat: <b>{m_cnt:,}</b>\n"
            f"• Karakter RP Terdaftar: <b>{c_cnt}</b>\n"
            f"• Face Claim Terkunci: <b>{f_cnt}</b>"
        )
        await smart_render(query, context, text, back_keyboard())

    elif action == "dash:backup_now" and query.from_user:
        from main import build_database_backup_buffer

        buf, ts_label, table_count = await build_database_backup_buffer(conn)
        try:
            await context.bot.send_document(
                chat_id=query.from_user.id,
                document=buf,
                caption=(
                    f"<b>{settings.circle_name} • MANUAL DATABASE BACKUP</b>\n\n"
                    f"• Timestamp: <code>{ts_label} ({settings.timezone})</code>\n"
                    f"• Total Tabel: <b>{table_count}</b>"
                ),
                parse_mode="HTML",
            )
            await query.answer("Backup dikirim ke PM lu!", show_alert=True)
        except Exception:
            await query.answer("Gagal kirim ke PM. Klik /start di PM bot dulu.", show_alert=True)

    elif action in ("dash:config", "dash:toggle_vgate", "dash:toggle_autodaily", "dash:toggle_autobackup"):
        toggle_map = {
            "dash:toggle_vgate": ("verification_gate", "Verification Gate"),
            "dash:toggle_autodaily": ("auto_daily", "Auto Daily Briefing"),
            "dash:toggle_autobackup": ("auto_backup", "Auto Weekly Backup (PM)"),
        }
        if action in toggle_map:
            cfg_key, label = toggle_map[action]
            nxt = "off" if await get_dynamic_setting(conn, cfg_key) == "on" else "on"
            await set_dynamic_setting(conn, cfg_key, nxt)
            await query.answer(f"{label}: {nxt.upper()}")
        else:
            await query.answer()

        vg = await get_dynamic_setting(conn, "verification_gate")
        ad = await get_dynamic_setting(conn, "auto_daily")
        ab = await get_dynamic_setting(conn, "auto_backup")
        inact = await get_dynamic_setting(conn, "inactive_days_limit")
        buttons = [
            [InlineKeyboardButton(f"Verification Gate: {vg.upper()}", callback_data="dash:toggle_vgate")],
            [
                InlineKeyboardButton(f"Auto-Daily: {ad.upper()}", callback_data="dash:toggle_autodaily"),
                InlineKeyboardButton(f"Auto-Backup PM: {ab.upper()}", callback_data="dash:toggle_autobackup"),
            ],
            [InlineKeyboardButton("📥 Backup Database ke PM Sekarang", callback_data="dash:backup_now")],
        ]
        text = (
            f"<b>⚙️ OTOMASI &amp; PENGATURAN SISTEM</b>\n\n"
            f"• Verification Gate: <b>{vg.upper()}</b>\n"
            f"• Auto Daily Briefing (08:00): <b>{ad.upper()}</b>\n"
            f"• Auto Weekly Backup (Minggu ke PM): <b>{ab.upper()}</b>\n"
            f"• Batas Hari Inaktif: <b>{inact} hari</b>\n"
            f"• Zona Waktu: <code>{settings.timezone}</code>"
        )
        await smart_render(query, context, text, back_keyboard(buttons))

    elif action == "dash:logs":
        await query.answer()
        rows = await conn.fetch("SELECT action, details, created_at FROM moderation_logs ORDER BY created_at DESC LIMIT 8")
        lines = [
            f"• [{r['created_at'].strftime('%d/%m %H:%M')}] <b>{r['action']}</b>\n  <i>{html.escape((r['details'] or '')[:70])}</i>"
            for r in rows
        ] or ["• Belum ada log aktivitas."]
        await smart_render(query, context, f"<b>📜 LOG AUDIT SISTEM</b>\n\n" + "\n".join(lines), back_keyboard())

    elif action == "dash:dictionary":
        await query.answer()
        text = (
            f"<b>📚 PANDUAN SINGKAT ADMIN {settings.circle_name}</b>\n\n"
            "<b>1. Tingkatan Jabatan</b>\n"
            "• <b>Founder &amp; Co-Founder</b>\n"
            "  Pemegang kendali penuh bot sekaligus otomatis menjadi Admin penuh di grup Telegram.\n"
            "• <b>Head Administrator</b>\n"
            "  Bisa mengangkat staff, mengubah peraturan, mengirim broadcast DM, dan mengunduh backup data.\n"
            "• <b>Administrator</b>\n"
            "  Bisa mengatur welcome/bye, filter kata kasar, membuat event, pengumuman grup, serta ban/kick anggota.\n"
            "• <b>Moderator</b>\n"
            "  Bisa memberi warning, mute sementara, menghapus pesan spam, dan memperbaiki typo nama/bio anggota.\n"
            "• <b>Member</b>\n"
            "  Anggota biasa yang sudah terdaftar dan memiliki VIP Card.\n\n"
            "<b>2. Perintah Penting yang Sering Dipakai</b>\n"
            "• <code>/setrole @user Founder</code>\n"
            "  Mengubah jabatan anggota di bot sekaligus menjadikannya Admin di grup.\n"
            "• <code>/setwelcome</code> &amp; <code>/setbye</code>\n"
            "  Atur pesan sambutan/perpisahan. Bisa reply Stiker, GIF, atau Foto agar ikut terkirim otomatis.\n"
            "• <code>/setrules</code>\n"
            "  Reply pesan teks peraturan panjang untuk menyimpannya ke command <code>/rules</code>.\n"
            "• <code>/announcement Judul | Isi</code>\n"
            "  Mengirim pengumuman resmi ke grup utama.\n"
            "• <code>/importwords kata1, kata2</code>\n"
            "  Memasukkan daftar kata terlarang sekaligus.\n\n"
            "<b>3. Cadangan Data Otomatis</b>\n"
            "• Setiap hari Minggu pukul 00:00 WIB, bot otomatis mengirim file backup seluruh data ke PM pemilik bot."
        )
        await smart_render(query, context, text, back_keyboard())
