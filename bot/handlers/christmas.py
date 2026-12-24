"""Private, self-service Christmas artwork. No profile or database writes."""
import asyncio
import io
import logging
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, UnidentifiedImageError
from telegram import InputFile

from bot import database as db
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


def today():
    return datetime.now(ZoneInfo("Asia/Jakarta")).date()


def seasonal(day=None):
    return START <= (day or today()) <= END


def available():
    return today() >= START


def menu():
    title = "RUTHLESS · CHRISTMAS" if seasonal() else "RUTHLESS · CHRISTMAS ARCHIVE"
    return (f"<b>{title}</b>\n24–25 Desember 2026\n\nLet's join Christmas. Buat frame foto profil Natalmu. Pilih PP Telegram atau unggah foto sendiri.",
            keyboard([[("Pakai PP Telegram", "mem:christmas:telegram:frame"), ("Kirim foto", "mem:christmas:upload_full:frame")],
                      [("Christmas Pack lainnya", "mem:christmas:pack")]], "mem:home"))


def pack_menu():
    return ("<b>CHRISTMAS PACK</b>\nArtwork Natal lainnya.",
            keyboard([[("Frame PNG", "mem:christmas:overlay:frame"), ("Photocard", "mem:christmas:photocard")],
                      [("Story", "mem:christmas:story")],
                      [("Greeting", "mem:christmas:greeting"), ("Banner", "mem:christmas:banner")]], "mem:christmas"))


def format_menu(kind):
    if kind == "frame":
        return menu()
    return (f"<b>{FORMATS[kind][0]}</b>\nPilih isi area agar foto penuh, atau utuh agar tidak terpotong. Foto sementara tidak mengganti profil.",
            keyboard([[("Foto IC · isi area", f"mem:christmas:ic:{kind}"), ("Foto IC · utuh", f"mem:christmas:ic_full:{kind}")],
                      [("Unggah · isi area", f"mem:christmas:upload:{kind}"), ("Unggah · utuh", f"mem:christmas:upload_full:{kind}")],
                      [("Unduh overlay PNG", f"mem:christmas:overlay:{kind}")]], "mem:christmas:pack"))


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


async def _active(user_id):
    rec = await get_member_record(user_id)
    return bool(rec and rec["status"] == "Active")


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


async def _send_art(context, chat_id, user_id, kind, data=None, mode="cover"):
    if not await _active(user_id):
        raise PermissionError("Akses member tidak aktif.")
    if kind in FORMATS:
        name = FORMATS[kind][1]
        payload = await asyncio.to_thread(compose, data, ASSETS / name, mode) if data is not None else await asyncio.to_thread((ASSETS / name).read_bytes)
    else:
        name = STATIC[kind][1]
        payload = await asyncio.to_thread((ASSETS / name).read_bytes)
    if not await _active(user_id):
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
    if not await _active(update.effective_user.id):
        await update.message.reply_text("Akses member belum aktif. Buka /start untuk cek status.")
        return
    text, kb = menu()
    sent = await update.message.reply_text(text, reply_markup=kb, parse_mode="HTML")
    context.user_data.update(ui_panel_msg_id=sent.message_id, ui_panel_chat_id=sent.chat_id)


async def action(query, context, value):
    if not available():
        return ("Christmas Pack tersedia mulai 24 Desember 2026.", keyboard([], "mem:home"))
    parts = value.split(":")[2:]
    if not parts:
        return menu()
    if parts == ["pack"]:
        return pack_menu()
    if len(parts) == 1 and parts[0] in FORMATS:
        return format_menu(parts[0])
    if len(parts) == 1 and parts[0] in STATIC:
        try:
            await _send_art(context, query.message.chat_id, query.from_user.id, parts[0])
            return menu()
        except Exception as exc:
            LOGGER.warning("Christmas artwork unavailable: %s", type(exc).__name__)
            return ("Artwork belum bisa dikirim. Coba lagi.", menu()[1])
    if len(parts) == 2 and parts[1] in FORMATS:
        operation, kind = parts
        if operation in {"upload","upload_full"}:
            begin(context, "mem_awaiting", "christmas_photo", query)
            context.user_data["mem_awaiting"].update(format=kind, panel=query.message.message_id, mode="fit" if operation=="upload_full" else "cover")
            return ("Kirim satu foto di chat ini (maksimal 10 MB).\nFoto tidak disimpan ke profil. Batal dengan tombol kembali.",
                    keyboard([], f"mem:christmas:{kind}"))
        if operation in {"telegram", "ic", "ic_full", "overlay"}:
            try:
                data = await _telegram_photo(context, query.from_user.id) if operation == "telegram" else await _own_photo(context, query.from_user.id) if operation in {"ic","ic_full"} else None
                await _send_art(context, query.message.chat_id, query.from_user.id, kind, data, mode="fit" if operation in {"telegram","ic_full"} else "cover")
                return format_menu(kind)
            except Exception as exc:
                LOGGER.warning("Christmas artwork unavailable: %s", type(exc).__name__)
                return ("Artwork belum bisa dibuat. Coba unggah satu foto baru.", format_menu(kind)[1])
    return menu()


async def handle_upload(update, context, flow):
    msg = update.message
    if (not available() or flow.get("format") not in FORMATS
            or flow.get("panel") != context.user_data.get("ui_panel_msg_id")
            or msg.chat_id != context.user_data.get("ui_panel_chat_id")):
        context.user_data.pop("mem_awaiting", None)
        return False
    if not msg.photo or msg.media_group_id:
        await msg.reply_text("Kirim satu foto Telegram, bukan album atau teks.")
        return True
    try:
        photo = msg.photo[-1]
        data = await _download(context.bot, photo.file_id, photo.file_size)
        await _send_art(context, msg.chat_id, update.effective_user.id, flow["format"], data, mode=flow.get("mode","cover"))
    except PermissionError:
        context.user_data.pop("mem_awaiting", None)
        await msg.reply_text("Akses member tidak aktif.")
        return True
    except Exception as exc:
        LOGGER.warning("Christmas upload rejected: %s", type(exc).__name__)
        await msg.reply_text("Foto belum bisa diproses. Kirim satu foto lain, maksimal 10 MB.")
        return True
    context.user_data.pop("mem_awaiting", None)
    text, kb = format_menu(flow["format"])
    await edit_tracked_panel(context, msg, text, kb)
    return True
