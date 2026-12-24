# RUTHLESS
Circle RP Telegram · Compact Foundation V1

## Untuk anggota
- Member baru: masuk grup, tekan **Verifikasi & masuk**. Member ID otomatis dibuat.
- Member lama: buka PM bot, tekan Start. Jika benar masih anggota grup dan tidak dibatasi, ID otomatis dibuat. ID/profil lama tidak diganti.
- PM: Profil, Circle, Roleplay, Bantuan; Staff panel hanya tampil sesuai role.
- RP recording: /startscene [judul] di grup; peserta lain /joinscene jika setuju transcript dibagikan ke chat itu, /leavescene berhenti merekam, host /endscene.

## Untuk staff
- /dashboard di PM. Moderasi → Anggota → pilih target → Warn/Mute/Unmute/Ban sesuai hak dan konfirmasi. Sanksi aktual harus berhasil di Telegram; kegagalan API tidak dianggap sukses. Bot perlu hak Restrict Members. **Mute/unmute manual hanya OWNER_ID (operator/co-founder) dan native pemilik grup.** Admin/moderator lain tetap bisa warn; filter otomatis memberi review, bukan mute hukuman. Gate verifikasi tetap bisa membatasi sementara sampai verifikasi berhasil.
- Owner bot (OWNER_ID) adalah operator teknis. Owner grup Telegram = Founder; operator dapat tetap Co-Founder. Founder dan native Telegram creator tidak dapat dimute/didemote lewat bot. Role Founder hanya dapat ditetapkan pada creator grup utama. Operator berhak import, back up, kelola sistem.
- Anggota → Import ID Telegram (operator saja): paste angka Telegram ID dipisah koma/spasi/baris, maks 50; preview anggota yang terverifikasi; Konfirmasi. Member lama mempertahankan ID. User restricted atau bukan anggota dilewati. Telegram Bot API tidak menyediakan seluruh roster.
- Anggota → Pendataan grup mengirim tombol PM daftar/cek ID setelah konfirmasi, tidak duplikat member.
- Bantuan/report privat, case list, log, filter dan konfigurasi; event terjadwal dan RSVP, cancel.
- Command lama tetap tersedia; slowmode menggunakan pengaturan native Telegram karena API versi ini tidak mendukung perubahan slowmode.

## Runtime & recovery
- Python 3.12, PostgreSQL, python-telegram-bot 21.7, start python main.py. Config ENV dari .env.example. DATABASE_URL harus menunjuk private PostgreSQL di project Railway yang sama.
- Railway Railpack; periksa build/start command di dashboard karena config as code lama tidak berlaku untuk beberapa service baru.
- Migrasi additive menambah 4 tabel (moderation_operations, verification_sessions, rp_scene_participants, member_feedback), kolom baru serta kompatibilitas legacy. Tidak mengosongkan tabel konfigurasi/anggota. Jangan menjalankan dua instance dengan token yang sama.
- JSON backup di PM operator adalah snapshot data, bukan pengganti pg_dump. Full backup sebelum deploy.
- Sebelum restart, selesaikan scene lama yang sedang direkam (kode lama menyimpan di RAM) dan form yang masih aktif. Tombol gate lama perlu review staff jika user masih terkunci.
- Run offline tests: python -m unittest discover -s tests -v (deps installed). Tests use dummy credentials; no real Telegram or DB.

## Premium V1.1 / Unsent
- Member Pass landscape 1080×620 dengan foto IC opsional (Profil → Edit profil → Foto IC), fallback foto Telegram atau monogram, tanpa QR palsu. /card di PM.
- Member Hub dan dashboard native Telegram; prioritas laporan nyata, detail pemulihan akses, menu lama ditata ulang. Akses mute/unmute, welcome/bye dan verifikasi masuk tetap.
- /menfess, /unsent, dan /confess membuka Unsent di PM. Terbit langsung setelah preview dan konfirmasi jika member aktif di database, masih tergabung di grup utama, dan subscribe kedua channel. Bot harus admin untuk mengecek anggota; Unsent harus boleh Post Messages.
- Railway variables: MAIN_CHANNEL_ID, MENFESS_CHANNEL_ID (ID numerik -100… direkomendasikan; @username untuk channel publik juga bisa). Opsional MAIN_CHANNEL_URL, MENFESS_CHANNEL_URL, MAIN_GROUP_URL untuk URL undangan t.me. Jangan ubah MAIN_GROUP_ID. Kedua channel harus terpisah dan bukan grup utama. Jika belum disetel, Unsent tertutup tanpa mengganggu bot.
- Teks maksimum 600 UTF-16 unit, satu foto, tautan Spotify/YouTube atau MP3/M4A maksimum 10 MB (file dengan tag umum audio dibersihkan; jika foto + file audio, file lagu terbit sebagai pesan terkait). Jangan kirim media yang memuat identitas, data pribadi atau audio yang tidak berhak dibagikan.
- No review queue. Kata terlarang, jeda 60 detik, maksimum 5 kiriman per 24 jam, token per draft dan ledgers untuk mencegah kiriman ganda. Draft PM berlaku 15 menit dalam memori; restart tidak menyimpan draft. Kirimanku menampilkan kiriman terakhir dan link post publik/privat bagi subscriber. Status tidak pasti jangan langsung diulang.
- Identitas pengirim tidak dicantumkan atau di-forward pada channel. Operator dan pemilik grup asli dapat menjalankan /menfessaudit MF-0024 di PM untuk kasus laporan. Member dapat mengirim keluhan dengan kode post melalui Bantuan. Metadata kiriman disimpan di PostgreSQL; teks/media tidak disalin ke DB. Penghapusan post menggunakan admin channel Telegram.
- Startup mengisi deskripsi/About profil bot apabila kosong; deskripsi lama yang sudah terisi tidak diubah.
- Migrasi aditif: users.ic_photo_file_id + menfess_posts. Backup full PostgreSQL sebelum deploy. Bot dan DB lama tidak perlu diganti.

### Member ID stability
Public Member IDs are independent of SQL row IDs. New registrations use a
transactional high-water counter, seeded above legacy sequence values and
historical Member IDs. Every existing Member ID remains unchanged; gaps in the
historical numbering are intentional and will not be filled. Existing members
who re-register or rejoin do not advance the counter. Failed transactions do
not commit a new public Member ID. Do not reset the `member_code_highwater`
setting or the underlying PostgreSQL sequences.

## Christmas Pack V1.2
- 24–25 Desember 2026 (WIB): Member Hub menampilkan tombol **Join Christmas** untuk anggota aktif.
- Buka PM bot /start → Join Christmas atau /christmas. Setelah event, perintah tetap membuka arsip.
- Frame PP langsung dari PP Telegram atau foto unggahan (tanpa crop). Photocard, Story, Greeting, Banner dan overlay transparan ada di Christmas Pack lainnya.
- Hasil dikirim sebagai dokumen PNG; foto sementara tidak mengganti profil. Greeting dan Banner hanya staff: Panel staff → Agenda & Info → Aset Natal selama event.
- Unggahan maksimum 10 MB; sesi input berlaku 5 menit. Tidak ada variabel Railway baru, publikasi otomatis, atau perubahan welcome/goodbye dan verifikasi.

### Sinkronisasi peran
- /dashboard → Anggota → Daftar anggota → pilih anggota → Lainnya → Ubah role → pilih role → Konfirmasi.
- Hak Restrict Members native tidak diberikan saat sinkronisasi role staff selain operator atau pemilik asli grup yang dilindungi. Hak ini juga memungkinkan ban/kick langsung di Telegram, jadi tindakan staff lain mengikuti izin bot.
- Hak admin yang sudah aktif di Telegram tidak otomatis berubah: lakukan sinkronisasi ulang role yang sama. Bot harus memiliki hak Promote Members serta dapat mengedit admin terkait.

## V1.2.1 Stability
- Status anggota diperiksa terhadap Telegram; inaktivitas chat menjadi laporan aktivitas, tidak lagi mengunci akses. Member ID lama tidak diubah. Pemulihan /start tidak membuka ban atau sanksi aktif.
- Gate menyimpan sesi dan izin sebelumnya sebelum membatasi member. Jika tombol awal gagal terkirim, /start atau /register menawarkan tombol yang sama; fase tidak pasti perlu pemeriksaan operator. Welcome, goodbye, dan flow masuk normal tetap.
- Mute/unmute khusus operator dan pemilik grup asli. Status media-only tidak dianggap mute. Snapshot izin individual dan hasil Telegram dicatat; kick parsial tidak disamarkan sebagai sukses.
- Role dan konfigurasi memakai izin konsisten pada tombol/command. Native role harus terverifikasi sebelum promosi internal. Hak admin lama perlu sinkronisasi eksplisit; tidak ada pencabutan massal.
- Laporan dan warning detail/log sensitif berada di PM. Bantuan menyediakan pencarian serta form lapor anggota. Direktori dapat diketuk, pagination mempertahankan pencarian.
- Join Christmas tetap terpisah dari Member Pass: PP Telegram atau upload foto/dokumen gambar dengan pemeriksaan anggota langsung, antrean render terbatas.
- Unsent menggunakan aturan filter yang sama, recheck dua channel sebelum kirim, history pribadi, preview foto/audio, dan penanganan kiriman parsial tanpa retry buta.
- Agenda memiliki siklus status, RSVP/batal, dan reservation reminder; scene mendukung keluar rekaman dan pemulihan ekspor; filter membaca entity URL, media, serta log nyata. Roleplay/FC lama tidak dihapus otomatis.
- Snapshot JSON konsisten dan tidak membawa nonce verifikasi atau transcript; tetap bukan pengganti pg_dump. Simpan backup dengan aman.
- Migrasi additive: verification_sessions.restriction_state, verification_sessions.previous_permissions dan moderation_operations.previous_permissions; tidak mereset data/ID/sequence. Membership tanpa row ditandai Inactive sampai lolos pemeriksaan asli.
- Konfigurasi Railway IaC perlu migrasi terpisah melalui CLI Railway terkait project; railway.toml belum diubah agar deployment lama tidak berubah diam-diam. Uji PostgreSQL dan Telegram produksi masih diperlukan.

## V1.2.3 Christmas Room / Mading
- Join Christmas: Frame PP, Photocard, Story (overlay transparan untuk video), Christmas Mading, dan Christmas Unsent; Member Pass tidak diubah.
- Mading menyimpan satu polaroid per member aktif dan pesan 1–120 karakter; mode My Christmas / Together. Foto JPG/PNG/WebP maksimal 3 MB, diolah JPEG hingga 900 px (maksimum 160 KB, tanpa EXIF); tidak mengubah foto profil. Pesan melewati filter teks. Tempel dilakukan setelah preview dan tombol Tempel ke Mading; hanya foto IC yang berhak dibagikan.
- Lihat Mading menghasilkan HTML terbaru dari data PostgreSQL, self-contained tanpa akses jaringan, API/domain baru atau server tambahan. Present Mode untuk merekam recap. Download adalah snapshot dan tidak berubah otomatis. Edit selama 24–25 Des WIB; hapus sendiri tetap tersedia melalui /mading setelah event, termasuk saat tidak aktif. Salinan lama tidak bisa ditarik kembali.
- Staff: Agenda & Info → Moderasi Mading. Hapus setelah konfirmasi. Maks 100 polaroid, tidak ada pemutaran musik atau upload video ke mading.
- Christmas Unsent: ucapan anonim dengan tema musiman dan verifikasi yang sama. Tombol Natal hanya aktif 24–25 Des WIB; draft lama tidak ditimpa. Tautan lama kembali ke Unsent biasa setelah event.
- Greeting opsional: operator/owner → Agenda & Info → Aset Natal → Jadwal greeting → Aktifkan 25 Des 00.00 WIB. Tidak ada pengiriman grup otomatis tanpa tombol aktivasi. Kirim sekali (toleransi 10 menit), no retry setelah delivery ambigu, tidak DM massal.
- /rapikanid (operator, PM) menampilkan preview perubahan kode publik, lalu konfirmasi satu kali. ID SQL, Telegram UID, role, membership tetap; kode lama bukan alias. Audit mapping old/new tersimpan. Buat snapshot pg_dump terbaru terlebih dahulu.
- Offline tests only; shared HTML preview can be opened offline, production Telegram/PostgreSQL not yet verified.

## V1.2.4 Night Mading
- Original room composition restored in evening color grade with subtle moving snow behind the board; reduced-motion preference respected.
- Continuous ropes and responsive grouping 4/3/2; polaroids use full original aspect or user's square, portrait 3:4, landscape 4:3 paper format. All formats preserve the entire photo.
- Optional shape is stored on the same one-photo-per-member record. Additive shape column defaults auto for existing board entries. No changes to Member Pass or prior posts.

## V1.2.12 — Field Manual
- Member: PM /start → Bantuan → Buku Panduan. Buku member dapat dibuka walau akses member sedang terbatas, setelah identitas terdaftar.
- Staff: /dashboard → Sistem → Panduan Staff. Pemilik grup aktual mendapat edisi Founder; staff lain mendapat edisi Staff. Operator memiliki tombol Panduan Operator terpisah.
- File self-contained HTML untuk dibuka offline di browser, pencarian/hashtag, ilustrasi, kuis, bookmark/progres lokal. Tidak ada server, domain, API, variabel Railway, database migration, atau command baru.
- Untuk update isi, ganti file yang sama di bot/assets/guides/ dengan nama RUTHLESS_PANDUAN_MEMBER.html, RUTHLESS_PANDUAN_STAFF.html, RUTHLESS_PANDUAN_FOUNDER.html, RUTHLESS_PANDUAN_OPERATOR.html. Jangan gabungkan panduan rahasia operator ke edisi member/staff. Tombol tidak perlu diubah. Deploy seperti biasa; salinan lama tidak berubah otomatis.
