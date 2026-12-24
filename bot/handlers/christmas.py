"""Private, self-service Christmas artwork. No profile or database writes."""
import asyncio
import io
import logging
from datetime import date, datetime, time
from pathlib import Path
from time import monotonic
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, UnidentifiedImageError
from telegram import InputFile, InlineKeyboardButton, InlineKeyboardMarkup

from bot import database as db
from bot.config import settings
from bot.lifecycle import registration_block_reason, registration_message, text_access
from bot.utils.panel_flow import begin, keyboard
from bot.utils.permissions import get_member_record
from bot.utils.ui_helper import edit_tracked_panel

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "christmas"
START, END = date(2026, 12, 24), date(2026, 12, 25)
MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 30_000_000
FORMATS = {"frame": ("Frame PP", "frame.png"),
           "photocard": ("Photocard", "photocard.png"),
           "story": ("Story", "story.png")}
STATIC = {"greeting": ("Greeting", "greeting.jpg"),
          "banner": ("Banner", "banner.jpg")}
LOGGER = logging.getLogger(__name__)
MAX_RENDER_JOBS = 2
RENDER_COOLDOWN = 8
_busy_users = set()
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def today():
    return datetime.now(ZoneInfo("Asia/Jakarta")).date()


def seasonal(day=None):
    return START <= (day or today()) <= END


def available():
    return today() >= START


def menu():
    title = "RUTHLESS · CHRISTMAS" if seasonal() else "RUTHLESS · CHRISTMAS ARCHIVE"
    rows=[[("Pakai PP Telegram", "mem:christmas:telegram:frame"), ("Kirim foto", "mem:christmas:upload_full:frame")],
          [("Christmas Pack lainnya", "mem:christmas:pack")],
          [("Christmas Mading", "mem:board")]]
    if seasonal() and settings.main_channel_id and settings.menfess_channel_id:
        rows.append([("🎄 Christmas Unsent","mf:christmas")])
    return (f"<b>{title}</b>\n24–25 Desember 2026\n\nA little piece of us.\nBuat frame, tempel polaroid, atau tulis ucapan Natal.",
            keyboard(rows, "mem:home"))


def pack_menu():
    return ("<b>CHRISTMAS PACK</b>\nArtwork Natal lainnya.",
            keyboard([[("Frame PNG", "mem:christmas:overlay:frame"), ("Photocard", "mem:christmas:photocard")],
                      [("Story", "mem:christmas:story")]], "mem:christmas"))


def format_menu(kind):
    if kind == "frame":
        return menu()
    return (f"<b>{FORMATS[kind][0]}</b>\nPilih isi area agar foto penuh, atau utuh agar tidak terpotong. Foto sementara tidak mengganti profil.",
            keyboard([[("Foto IC · isi area", f"mem:christmas:ic:{kind}"), ("Foto IC · utuh", f"mem:christmas:ic_full:{kind}")],
                      [("Unggah · isi area", f"mem:christmas:upload:{kind}"), ("Unggah · utuh", f"mem:christmas:upload_full:{kind}")],
                      [("Overlay Story · untuk video" if kind=="story" else "Unduh overlay PNG", f"mem:christmas:overlay:{kind}")]], "mem:christmas:pack"))


def compose(photo_bytes, overlay_path, mode="fit"):
    """Cover the window or preserve the whole source with feathered matching blurred backing."""
    if not photo_bytes or len(photo_bytes) > MAX_BYTES:
        raise ValueError("Ukuran foto tidak sesuai.")
    try:
        with Image.open(io.BytesIO(photo_bytes)) as source:
            if (source.format not in {"JPEG", "PNG", "WEBP"}
                    or getattr(source, "n_frames", 1) != 1
                    or source.width * source.height > MAX_PIXELS
                    or max(source.size) > 8000
                    or min(source.size) < 16):
                raise ValueError("Format atau ukuran foto tidak sesuai.")
            image = ImageOps.exif_transpose(source).convert("RGB")
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValueError("Foto tidak dapat dibaca.") from exc

    with Image.open(overlay_path) as asset:
        overlay = asset.convert("RGBA")
    alpha = overlay.getchannel("A")
    # Authors can feather the edges; only the genuinely clear area determines the fit.
    window = alpha.point(lambda value: 255 if value < 128 else 0).getbbox()
    if not window:
        raise ValueError("Overlay tidak memiliki ruang foto.")
    x, y, right, bottom = window
    window_size = (right-x, bottom-y)
    # Extend behind feathered edges so no checkerboard or dark outline appears.
    base = ImageOps.fit(image, overlay.size, Image.Resampling.LANCZOS)
    base = ImageEnhance.Brightness(base.filter(ImageFilter.GaussianBlur(28))).enhance(.75)
    if mode == "cover":
        fitted = ImageOps.fit(image, window_size, Image.Resampling.LANCZOS, centering=(.5,.36))
        base.paste(fitted, (x,y))
    elif mode == "fit":
        fitted = ImageOps.contain(image, window_size, Image.Resampling.LANCZOS)
        # Soften only the internal edges of a fitted photo; opaque photo remains
        # sharp and its full aspect ratio is preserved.
        mask = Image.new("L", fitted.size, 255)
        pen = ImageDraw.Draw(mask)
        fw,fh = fitted.size
        feather = min(28,max(2, min(fw,fh)//18))
        for i in range(feather):
            v = int(255 * (i / feather)**0.75)
            if fw < window_size[0]:
                pen.line((i,0,i,fh-1),fill=v)
                pen.line((fw-1-i,0,fw-1-i,fh-1),fill=v)
            if fh < window_size[1]:
                pen.line((0,i,fw-1,i),fill=v)
                pen.line((0,fh-1-i,fw-1,fh-1-i),fill=v)
        base.paste(fitted, (x+(window_size[0]-fw)//2, y+(window_size[1]-fh)//2), mask)
    else:
        raise ValueError("Mode foto tidak tersedia.")
    base = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
    result = io.BytesIO()
    base.save(result, format="PNG")
    return result.getvalue()


async def _active(user_id, context):
    """Fail closed if live group eligibility is unavailable or stale."""
    try:
        rec = await get_member_record(user_id)
        if not rec or rec["status"] != "Active":
            return False
        actual = await context.bot.get_chat_member(settings.main_group_id, user_id)
        return not await registration_block_reason(actual, user_id) and text_access(actual)
    except Exception as exc:
        LOGGER.warning("Christmas eligibility unavailable: %s", type(exc).__name__)
        return False


def _upload_media(msg):
    if getattr(msg, "media_group_id", None):
        raise ValueError("Kirim satu foto, bukan album.")
    if getattr(msg, "photo", None):
        return msg.photo[-1]
    document = getattr(msg, "document", None)
    if document:
        mime = (document.mime_type or "").lower()
        ext = Path(document.file_name or "").suffix.lower()
        if mime in IMAGE_MIMES or (mime in {"", "application/octet-stream"} and ext in IMAGE_EXTENSIONS):
            return document
    raise ValueError("Kirim foto Telegram atau dokumen JPG, PNG, WebP (maksimal 10 MB).")


async def _enqueue(context, chat_id, user_id, kind, loader, mode="fit"):
    """Bound total concurrent jobs and never block Telegram polling on Pillow."""
    if user_id in _busy_users:
        raise ValueError("Artwork sebelumnya masih diproses.")
    if monotonic() < context.user_data.get("christmas_next_render", 0):
        raise ValueError("Tunggu 8 detik sebelum membuat artwork lain.")
    if len(_busy_users) >= MAX_RENDER_JOBS:
        raise ValueError("Antrean artwork penuh. Coba lagi sebentar.")
    _busy_users.add(user_id)
    context.user_data["christmas_next_render"] = monotonic() + RENDER_COOLDOWN

    async def run():
        try:
            if not await _active(user_id, context):
                raise PermissionError("Akses member belum aktif atau keanggotaan grup tidak bisa diverifikasi.")
            data = await loader() if loader is not None else None
            await _send_art(context, chat_id, user_id, kind, data, mode=mode)
        except PermissionError:
            await context.bot.send_message(chat_id, "Akses member belum aktif atau keanggotaan grup tidak bisa diverifikasi. Buka /start untuk cek status.")
        except ValueError:
            await context.bot.send_message(chat_id, "Foto belum bisa diproses. Pakai JPG, PNG, WebP maksimal 10 MB atau pilih foto lain.")
        except Exception as exc:
            LOGGER.warning("Christmas render rejected: %s", type(exc).__name__)
            await context.bot.send_message(chat_id, "Artwork belum bisa dikirim. Coba lagi.")
        finally:
            _busy_users.discard(user_id)

    try:
        await context.bot.send_message(chat_id, "Artwork sedang diproses. Hasil akan dikirim ke chat ini.")
        context.application.create_task(run())
    except BaseException:
        _busy_users.discard(user_id)
        raise



async def _download(bot, file_id, size=None):
    if size is not None and size > MAX_BYTES:
        raise ValueError("Foto melebihi 10 MB.")
    file = await bot.get_file(file_id)
    if file.file_size is not None and file.file_size > MAX_BYTES:
        raise ValueError("Foto melebihi 10 MB.")
    data = bytes(await file.download_as_bytearray())
    if len(data) > MAX_BYTES:
        raise ValueError("Foto melebihi 10 MB.")
    return data


async def _telegram_photo(context, user_id):
    photos = await context.bot.get_user_profile_photos(user_id=user_id, limit=1)
    if not photos or not photos.photos:
        raise ValueError("Foto profil Telegram tidak ditemukan.")
    photo = photos.photos[0][-1]
    return await _download(context.bot, photo.file_id, photo.file_size)


async def _own_photo(context, user_id):
    async with db.POOL.acquire() as conn:
        file_id = await conn.fetchval("SELECT ic_photo_file_id FROM users WHERE telegram_id=$1", user_id)
    return await _download(context.bot, file_id) if file_id else await _telegram_photo(context, user_id)


async def _staff_active(user_id, context):
    """Live staff authority for official assets, never just an old button."""
    from bot.utils.permissions import is_owner
    try:
        rec=await get_member_record(user_id)
        if not rec or rec["status"]!="Active":
            return False
        actual=await context.bot.get_chat_member(settings.main_group_id,user_id)
        if await registration_block_reason(actual,user_id) or not text_access(actual):
            return False
        if is_owner(user_id):
            return True
        return (rec.get("hierarchy_level") or 6)<=5 and actual.status in ("administrator","creator") and (
            rec.get("role_name")!="Founder" or actual.status=="creator")
    except Exception:
        return False


GREETING_KEY="christmas_2026_greeting_state"
GREETING_TEXT=("<b>RUTHLESS / CHRISTMAS ’26</b>\n"
               "<i>Our first December together.</i>\n\n"
               "Merry Christmas buat yang merayakan. Buat yang enggak, enjoy the holiday. "
               "Terima kasih sudah jadi bagian dari circle ini.\n\n"
               "Satu foto, beberapa kata. Tinggalkan kenangan Natalmu di Christmas Mading.")


async def _greeting_admin(context,uid):
    from bot.moderation_service import can_manage_mute
    return await _staff_active(uid,context) and await can_manage_mute(context.bot,uid)


def staff_menu() :
    return ("<b>Aset Natal · Staff</b>\nGreeting dan banner untuk pengumuman. Jadwal resmi bisa diaktifkan operator atau pemilik grup.",
            keyboard([[("Greeting", "dash:christmas:greeting"), ("Banner", "dash:christmas:banner")],
                      [("Jadwal greeting", "dash:christmas:schedule")]], "dash:agenda"))


async def staff_action(query,context,value):
    if not seasonal():
        return ("Event Natal sudah tidak aktif.",keyboard([],"dash:agenda"))
    if not await _staff_active(query.from_user.id,context):
        return ("Akses khusus staff aktif.",keyboard([],"mem:home"))
    kind=value.rsplit(":",1)[-1]
    if kind in ("schedule","schedule_on","schedule_off"):
        if not await _greeting_admin(context,query.from_user.id):
            return ("Jadwal greeting khusus operator dan pemilik grup.",staff_menu()[1])
        now=datetime.now(ZoneInfo("Asia/Jakarta"))
        async with db.POOL.acquire() as conn:
            state=await conn.fetchval("SELECT value FROM bot_settings WHERE key=$1",GREETING_KEY) or "off"
            if kind=="schedule_on" and now.date()==START and state in ("off","cancelled"):
                state=await conn.fetchval("""INSERT INTO bot_settings(key,value) VALUES($1,'scheduled')
                    ON CONFLICT(key) DO UPDATE SET value='scheduled',updated_at=NOW()
                    WHERE bot_settings.value IN ('off','cancelled') RETURNING value""",GREETING_KEY) or state
            elif kind=="schedule_off" and state=="scheduled":
                state=await conn.fetchval("""UPDATE bot_settings SET value='cancelled',updated_at=NOW()
                    WHERE key=$1 AND value='scheduled' RETURNING value""",GREETING_KEY) or state
        labels={"off":"Belum dijadwalkan","scheduled":"Terjadwal","sending":"Sedang diproses","sent":"Terkirim","cancelled":"Dibatalkan","uncertain":"Belum pasti terkirim","failed":"Gagal"}
        rows=[]
        if now.date()==START and state in ("off","cancelled"):
            rows.append([("Aktifkan 25 Des · 00.00 WIB","dash:christmas:schedule_on")])
        if state=="scheduled":rows.append([("Batalkan","dash:christmas:schedule_off")])
        return (f"<b>Greeting grup utama</b>\n25 Desember · 00.00 WIB\nStatus: {labels.get(state,'Perlu diperiksa')}\n\n"+GREETING_TEXT+"\n\nGambar: aset Greeting. Tombol: Join Christmas. Hanya satu kali, tanpa DM massal.",
                keyboard(rows,"dash:christmas"))
    if kind in STATIC:
        try:
            await _send_art(context,query.message.chat_id,query.from_user.id,kind)
        except PermissionError:
            return ("Akses khusus staff aktif.",keyboard([],"mem:home"))
        except Exception as exc:
            LOGGER.warning("Christmas staff download failed: %s",type(exc).__name__)
            return ("File belum bisa dikirim. Coba lagi.",staff_menu()[1])
    return staff_menu()


async def _send_art(context, chat_id, user_id, kind, data=None, mode="cover"):
    gate=_staff_active if kind in STATIC else _active
    if not await gate(user_id, context):
        raise PermissionError("Akses member tidak aktif.")
    if kind in FORMATS:
        name = FORMATS[kind][1]
        payload = await asyncio.to_thread(compose, data, ASSETS / name, mode) if data is not None else await asyncio.to_thread((ASSETS / name).read_bytes)
    else:
        name = STATIC[kind][1]
        payload = await asyncio.to_thread((ASSETS / name).read_bytes)
    if not await gate(user_id, context):
        raise PermissionError("Akses member tidak aktif.")
    await context.bot.send_document(chat_id=chat_id, document=InputFile(payload, filename=f"RUTHLESS_Christmas_{name}"))


async def cancel_upload_on_command(update, context):
    # A different PM command ends only the temporary Christmas input flow.
    if context.user_data.get("mem_awaiting", {}).get("kind") == "christmas_photo":
        context.user_data.pop("mem_awaiting", None)


async def cmd(update, context):
    if not update.message or not update.effective_user or not update.effective_chat or update.effective_chat.type != "private":
        return
    context.user_data.pop("mem_awaiting", None)
    context.user_data.pop("admin_awaiting", None)
    if context.user_data.get("unsent_draft"):
        context.user_data["unsent_draft"].pop("input", None)
    if not available():
        await update.message.reply_text("Christmas Pack tersedia mulai 24 Desember 2026.")
        return
    if not await _active(update.effective_user.id, context):
        await update.message.reply_text("Akses member belum aktif atau keanggotaan grup tidak bisa diverifikasi. Buka /start untuk cek status.")
        return
    text, kb = menu()
    sent = await update.message.reply_text(text, reply_markup=kb, parse_mode="HTML")
    context.user_data.update(ui_panel_msg_id=sent.message_id, ui_panel_chat_id=sent.chat_id)


async def action(query, context, value):
    if not available():
        return ("Christmas Pack tersedia mulai 24 Desember 2026.", keyboard([], "mem:home"))
    if not await _active(query.from_user.id, context):
        return ("Akses member belum aktif atau keanggotaan grup tidak bisa diverifikasi.", keyboard([], "mem:home"))
    parts = value.split(":")[2:]
    if not parts:
        return menu()
    if parts == ["pack"]:
        return pack_menu()
    if len(parts) == 1 and parts[0] in FORMATS:
        return format_menu(parts[0])
    if len(parts) == 1 and parts[0] in STATIC:
        # Stale member panel buttons cannot expose staff-only downloads.
        return pack_menu()
    if len(parts) == 2 and parts[1] in FORMATS:
        operation, kind = parts
        if operation in {"upload","upload_full"}:
            begin(context, "mem_awaiting", "christmas_photo", query)
            context.user_data["mem_awaiting"].update(format=kind, panel=query.message.message_id, mode="fit" if operation=="upload_full" else "cover")
            return ("Kirim satu foto atau dokumen JPG, PNG, WebP (maksimal 10 MB).\nFoto tidak disimpan ke profil. Batal dengan tombol kembali.",
                    keyboard([], f"mem:christmas:{kind}"))
        if operation in {"telegram", "ic", "ic_full", "overlay"}:
            try:
                uid = query.from_user.id
                loader = (lambda: _telegram_photo(context, uid)) if operation == "telegram" else (lambda: _own_photo(context, uid)) if operation in {"ic","ic_full"} else None
                await _enqueue(context, query.message.chat_id, uid, kind, loader, mode="fit" if operation in {"telegram","ic_full"} else "cover")
                return format_menu(kind)
            except ValueError as exc:
                return (str(exc), format_menu(kind)[1])
    return menu()


async def handle_upload(update, context, flow):
    msg = update.message
    if (not available() or flow.get("format") not in FORMATS
            or flow.get("panel") != context.user_data.get("ui_panel_msg_id")
            or msg.chat_id != context.user_data.get("ui_panel_chat_id")):
        context.user_data.pop("mem_awaiting", None)
        return False
    if not await _active(update.effective_user.id, context):
        context.user_data.pop("mem_awaiting", None)
        await msg.reply_text("Akses member belum aktif atau keanggotaan grup tidak bisa diverifikasi.")
        return True
    try:
        media = _upload_media(msg)
        if media.file_size is not None and media.file_size > MAX_BYTES:
            raise ValueError("Foto melebihi 10 MB.")
        loader = lambda: _download(context.bot, media.file_id, media.file_size)
        await _enqueue(context, msg.chat_id, update.effective_user.id, flow["format"], loader, mode=flow.get("mode","cover"))
    except ValueError as exc:
        await msg.reply_text(str(exc))
        return True
    context.user_data.pop("mem_awaiting", None)
    text, kb = format_menu(flow["format"])
    await edit_tracked_panel(context, msg, text, kb)
    return True


async def scheduled_greeting(context, now=None):
    """Only send once when an authorized operator has enabled this exact post."""
    now=now or datetime.now(ZoneInfo("Asia/Jakarta"))
    now=now.astimezone(ZoneInfo("Asia/Jakarta"))
    if now.date()!=END or not time(0,0)<=now.time()<time(0,10):
        return
    if db.POOL is None:
        return
    async with db.POOL.acquire() as conn:
        claim=await conn.fetchval("""UPDATE bot_settings SET value='sending',updated_at=NOW()
            WHERE key=$1 AND value='scheduled' RETURNING value""",GREETING_KEY)
    if not claim:
        return
    result="uncertain"
    try:
        me=await context.bot.get_me()
        if not me.username:
            raise ValueError("Missing bot username")
        payload=await asyncio.to_thread((ASSETS/"greeting.jpg").read_bytes)
        markup=InlineKeyboardMarkup([[InlineKeyboardButton("Join Christmas",url=f"https://t.me/{me.username}?start=christmas")]])
        await context.bot.send_photo(settings.main_group_id,InputFile(payload,filename="RUTHLESS_Christmas_Greeting.jpg"),
            caption=GREETING_TEXT,parse_mode="HTML",reply_markup=markup)
        result="sent"
    except Exception as exc:
        from telegram.error import BadRequest,Forbidden
        if isinstance(exc,(BadRequest,Forbidden,ValueError,FileNotFoundError)):
            result="failed"
        LOGGER.warning("Christmas greeting delivery: %s",type(exc).__name__)
    async with db.POOL.acquire() as conn:
        await conn.execute("UPDATE bot_settings SET value=$2,updated_at=NOW() WHERE key=$1 AND value='sending'",GREETING_KEY,result)
