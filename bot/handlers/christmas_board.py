"""Self-contained private Christmas mading snapshots with explicit consent."""
import asyncio
import html
import io
import logging
from datetime import datetime, timezone
from time import monotonic
from PIL import Image, ImageOps, ImageEnhance, UnidentifiedImageError
from telegram import InputFile

from bot import database as db
from bot.config import settings
from bot.lifecycle import registration_block_reason, text_access
from bot.utils.permissions import get_member_record, is_owner
from bot.utils.panel_flow import begin, keyboard, flow_valid
from bot.utils.ui_helper import edit_tracked_panel
from bot.handlers import christmas

YEAR = 2026
MAX_ENTRIES = 100
MAX_UPLOAD = 3 * 1024 * 1024
MAX_THUMBNAIL = 160_000
MAX_HTML = 24_000_000
LOCK = 20261224015
DRAFT_TTL = 300
BOARD_KINDS = {"christmas_board_photo", "christmas_board_caption", "christmas_board_confirm", "christmas_board_delete"}
PROFILE_LOCK = set()
LOGGER = logging.getLogger(__name__)


def _render(entries, preview=False):
    # Lazy import so no circular dependency with the seasonal artwork module.
    from bot.utils.christmas_board_render import render_board
    data = render_board(entries, preview=preview, generated_at=datetime.now(timezone.utc))
    if not isinstance(data, bytes) or len(data) > MAX_HTML:
        raise ValueError("Ukuran mading tidak sesuai.")
    return data


def thumbnail(raw):
    """Decode only still JPG/PNG/WebP; strip EXIF and store small JPEG."""
    if not raw or len(raw) > MAX_UPLOAD:
        raise ValueError("Ukuran foto tidak sesuai.")
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if (source.format not in {"JPEG", "PNG", "WEBP"}
                    or getattr(source, "n_frames", 1) != 1
                    or source.width * source.height > christmas.MAX_PIXELS
                    or max(source.size) > 8000 or min(source.size) < 16):
                raise ValueError("Format atau ukuran foto tidak sesuai.")
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((900,900),Image.Resampling.LANCZOS)
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValueError("Foto tidak dapat dibaca.") from exc
    for dimension in (900,800,700,600,512):
        image.thumbnail((dimension,dimension),Image.Resampling.LANCZOS)
        for quality in (92,88,84,80,75):
            out=io.BytesIO()
            image.save(out,"JPEG",quality=quality,optimize=True)
            if 0<len(out.getbuffer())<=MAX_THUMBNAIL:
                return out.getvalue()
    raise ValueError("Foto terlalu besar untuk mading.")


def valid_caption(text):
    caption=" ".join((text or "").split())
    return caption if 1<=len(caption)<=120 else None


async def _active(context, user_id):
    """A database row alone is not permission to view a fresh board."""
    try:
        rec=await get_member_record(user_id)
        if not rec or rec["status"]!="Active":
            return None
        native=await context.bot.get_chat_member(settings.main_group_id,user_id)
        if await registration_block_reason(native,user_id) or not text_access(native):
            return None
        return dict(rec)
    except Exception as exc:
        LOGGER.warning("Christmas board eligibility unavailable: %s",type(exc).__name__)
        return None


async def _own(conn,user_id):
    return await conn.fetchrow("""SELECT user_id,created_at,updated_at
        FROM christmas_board WHERE event_year=$1 AND user_id=$2""",YEAR,user_id)


async def _entries(conn):
    rows=await conn.fetch("""SELECT u.display_name,b.kind,b.shape,b.caption,b.photo,b.created_at
        FROM christmas_board b JOIN users u ON u.id=b.user_id
        WHERE b.event_year=$1 ORDER BY b.created_at,b.user_id LIMIT $2""",YEAR,MAX_ENTRIES)
    return [dict(r) for r in rows]


async def _save(conn,user_id,caption,photo,kind="solo",shape="auto"):
    if kind not in {"solo","together"} or shape not in {"auto","square","portrait","landscape"} or not valid_caption(caption) or not photo or len(photo)>MAX_THUMBNAIL:
        raise ValueError("Kiriman belum lengkap.")
    async with conn.transaction():
        # All insertions lock the event count, so concurrent first submissions
        # cannot pass a check that would bring the board over capacity.
        await conn.execute("SELECT pg_advisory_xact_lock($1::bigint)",LOCK)
        own=await _own(conn,user_id)
        if not own:
            count=await conn.fetchval("SELECT count(*) FROM christmas_board WHERE event_year=$1",YEAR)
            if count>=MAX_ENTRIES:
                return False
        await conn.execute("""INSERT INTO christmas_board(event_year,user_id,caption,photo,kind,shape)
            VALUES($1,$2,$3,$4,$5,$6)
            ON CONFLICT(event_year,user_id) DO UPDATE SET
            caption=EXCLUDED.caption,photo=EXCLUDED.photo,kind=EXCLUDED.kind,shape=EXCLUDED.shape,updated_at=NOW()
            WHERE (christmas_board.caption,christmas_board.photo,christmas_board.kind,christmas_board.shape)
              IS DISTINCT FROM (EXCLUDED.caption,EXCLUDED.photo,EXCLUDED.kind,EXCLUDED.shape)""",YEAR,user_id,caption,photo,kind,shape)
        return True


def _kb(active=True):
    rows=[]
    if christmas.seasonal() and active:
        rows.append([("Tempel / Edit polaroid","mem:board:write")])
    if active and christmas.available():
        rows.append([("Lihat Mading","mem:board:view")])
    rows.append([("Hapus kiriman","mem:board:delete")])
    return keyboard(rows,"mem:christmas" if active else "mem:home")


def home(active=True):
    state="Terbuka 24–25 Desember 2026." if christmas.seasonal() else "Arsip Christmas 2026."
    return (f"<b>RUTHLESS · CHRISTMAS MADING</b>\n{state}\n\nSatu foto (maks 3 MB) dan kata pendek (maks 120 karakter). Pilih My Christmas atau Together. Buka mading terbaru sebagai file HTML.",_kb(active))


def _new_flow(context,q,kind):
    begin(context,"mem_awaiting",kind,q)
    flow=context.user_data["mem_awaiting"]
    flow["panel"]=q.message.message_id
    # Purge abandoned image bytes after TTL even if no more messages arrive.
    def expire():
        if context.user_data.get("mem_awaiting") is flow:
            context.user_data.pop("mem_awaiting",None)
    asyncio.get_running_loop().call_later(DRAFT_TTL,expire)
    return flow


async def cmd(update,context):
    """PM shortcut also keeps self-deletion available to former members."""
    if not update.message or not update.effective_user or not update.effective_chat or update.effective_chat.type!="private":
        return
    context.user_data.pop("mem_awaiting",None)
    context.user_data.pop("admin_awaiting",None)
    if context.user_data.get("unsent_draft"):
        context.user_data["unsent_draft"].pop("input",None)
        context.user_data["unsent_draft"].pop("previewed",None)
    rec=await get_member_record(update.effective_user.id)
    if not rec:
        await update.message.reply_text("Tidak ada identitas member.")
        return
    active=bool(await _active(context,update.effective_user.id))
    text,kb=home(active)
    if not active:
        text="<b>Mading Natal</b>\nAkses mading hanya untuk member aktif. Kamu tetap dapat menghapus kiriman sendiri."
    if not christmas.available() and active:
        text="Mading dibuka mulai 24 Desember 2026."
    sent=await update.message.reply_text(text,parse_mode="HTML",reply_markup=kb)
    context.user_data.update(ui_panel_msg_id=sent.message_id,ui_panel_chat_id=sent.chat_id)


async def action(q,context,value,flow=None):
    uid=q.from_user.id
    chat_id=q.message.chat_id
    # Only self-delete is a recovery operation; no board content is returned.
    if value in {"mem:board:delete","mem:board:delete_confirm"}:
        rec=await get_member_record(uid)
        if not rec:
            return "Tidak ada kiriman.",keyboard([],"mem:home")
        async with db.POOL.acquire() as conn:
            own=await _own(conn,rec["id"])
            if not own:
                return "Tidak ada kiriman untuk dihapus.",keyboard([],"mem:home")
            if value=="mem:board:delete":
                draft=_new_flow(context,q,"christmas_board_delete")
                draft["updated_at"]=own["updated_at"]
                return ("Hapus polaroid dan pesan dari mading terbaru? File HTML yang sudah diunduh orang lain tidak bisa ditarik kembali.",
                        keyboard([[("Ya, hapus","mem:board:delete_confirm"),("Batal","mem:home")]]))
            if not flow or flow.get("kind")!="christmas_board_delete":
                return "Konfirmasi kedaluwarsa. Buka menu hapus lagi.",keyboard([[("Hapus kiriman","mem:board:delete")]],"mem:home")
            result=await conn.execute("""DELETE FROM christmas_board WHERE event_year=$1 AND user_id=$2 AND updated_at=$3""",YEAR,rec["id"],flow["updated_at"])
        return ("Kiriman dihapus dari mading terbaru." if result!="DELETE 0" else "Kiriman berubah. Buka menu hapus lagi.",
                keyboard([],"mem:home"))
    rec=await _active(context,uid)
    if not rec:
        return "Akses mading hanya untuk member aktif.",keyboard([[("Hapus kiriman","mem:board:delete")]],"mem:home")
    if not christmas.available():
        return "Mading dibuka mulai 24 Desember 2026.",keyboard([],"mem:christmas")
    if value=="mem:board":
        return home()
    if value=="mem:board:view":
        if monotonic()<context.user_data.get("board_next_view",0):
            return "Tunggu sebentar sebelum membuka mading lagi.",_kb()
        if uid in PROFILE_LOCK or len(PROFILE_LOCK)>=2:
            return "Mading sedang disiapkan. Coba lagi sebentar.",_kb()
        context.user_data["board_next_view"]=monotonic()+5
        PROFILE_LOCK.add(uid)
        try:
            async with db.POOL.acquire() as conn:
                entries=await _entries(conn)
            payload=await asyncio.to_thread(_render,entries)
            if not await _active(context,uid):
                return "Akses mading tidak tersedia.",keyboard([],"mem:home")
            await context.bot.send_document(chat_id,InputFile(payload,filename="RUTHLESS_Christmas_Mading.html"),
                caption=f"Mading terbaru · {len(entries)} polaroid. Buka file HTML di browser.")
        except Exception as exc:
            LOGGER.warning("Christmas board snapshot unavailable: %s",type(exc).__name__)
            return "Mading belum bisa dibuat. Coba lagi.",_kb()
        finally:
            PROFILE_LOCK.discard(uid)
        return home()
    if not christmas.seasonal():
        return "Periode kiriman sudah ditutup. Kamu masih bisa melihat atau menghapus kiriman sendiri.",_kb()
    if value=="mem:board:write":
        return ("<b>Pilih polaroid</b>\nMy Christmas: foto IC sendiri.\nTogether: foto bareng teman/keluarga RP.\nSatu kiriman per member; mode lain akan menggantikan kiriman lama.",
                keyboard([[("My Christmas","mem:board:mode:solo"),("Together","mem:board:mode:together")]],"mem:board"))
    if value in {"mem:board:mode:solo","mem:board:mode:together"}:
        kind=value.rsplit(":",1)[-1]
        prefix=f"mem:board:shape:{kind}:"
        return ("<b>Bentuk polaroid</b>\nFull mengikuti ukuran asli foto. Preset tetap menampilkan seluruh foto tanpa crop.",
                keyboard([[("Full • Auto",prefix+"auto")],[("1:1",prefix+"square"),("3:4",prefix+"portrait"),("4:3",prefix+"landscape")]],"mem:board:write"))
    if value.startswith("mem:board:shape:"):
        parts=value.split(":")
        if len(parts)!=5 or parts[3] not in {"solo","together"} or parts[4] not in {"auto","square","portrait","landscape"}:
            return home()
        draft=_new_flow(context,q,"christmas_board_photo")
        draft["board_kind"],draft["shape"]=parts[3:]
        note=" Pastikan semua teman/keluarga RP yang ditampilkan sudah setuju." if draft["board_kind"]=="together" else ""
        return ("<b>Tempel polaroid</b>\nKirim satu foto atau dokumen JPG, PNG, WebP (maks 3 MB). Hanya foto IC yang kamu berhak bagikan; jangan unggah data pribadi OOC."+note+" Setelah itu tulis pesan maks 120 karakter.",
                keyboard([],"mem:board"))
    if value=="mem:board:confirm":
        if not flow or flow.get("kind")!="christmas_board_confirm" or not flow.get("photo") or not valid_caption(flow.get("caption")):
            return "Draft kedaluwarsa. Buat polaroid lagi.",_kb()
        async with db.POOL.acquire() as conn:
            from bot.handlers.filter_watcher import forbidden_match
            if await forbidden_match(conn,flow["caption"]):
                return "Pesan tidak lolos filter kata. Buat polaroid lagi dengan kata berbeda.",_kb()
            ok=await _save(conn,rec["id"],flow["caption"],flow["photo"],flow.get("board_kind","solo"),flow.get("shape","auto"))
        return ("Polaroid sudah tertempel. Buka mading untuk melihat hasil terbaru." if ok else "Mading sudah penuh (100 polaroid). Kiriman belum disimpan.",_kb())
    return home()


async def handle_input(update,context,flow):
    msg=update.message
    uid=update.effective_user.id
    if not christmas.seasonal():
        context.user_data.pop("mem_awaiting",None)
        await msg.reply_text("Periode kiriman sudah ditutup.")
        return True
    rec=await _active(context,uid)
    if not rec:
        context.user_data.pop("mem_awaiting",None)
        await msg.reply_text("Akses mading hanya untuk member aktif.")
        return True
    if flow["kind"]=="christmas_board_photo":
        try:
            media=christmas._upload_media(msg)
            if media.file_size is not None and media.file_size>MAX_UPLOAD:
                raise ValueError("Foto melebihi 3 MB.")
            raw=await christmas._download(context.bot,media.file_id,media.file_size)
            photo=await asyncio.to_thread(thumbnail,raw)
        except Exception as exc:
            LOGGER.warning("Christmas board photo rejected: %s",type(exc).__name__)
            await msg.reply_text("Kirim satu foto JPG, PNG, WebP maksimal 3 MB, bukan album.")
            return True
        if flow_valid(context,"mem_awaiting",msg.chat_id) is not flow:
            return True
        flow.update(kind="christmas_board_caption",photo=photo)
        await edit_tracked_panel(context,msg,"<b>Pesan polaroid</b>\nTulis beberapa kata, maksimal 120 karakter. Jangan masukkan informasi pribadi.",keyboard([],"mem:board"))
        flow["panel"]=context.user_data.get("ui_panel_msg_id")
        return True
    if flow["kind"]=="christmas_board_caption":
        caption=valid_caption(getattr(msg,"text",None))
        if not caption:
            await msg.reply_text("Tulis pesan 1–120 karakter.")
            return True
        entry={"display_name":rec.get("display_name") or "Member","kind":flow.get("board_kind","solo"),"shape":flow.get("shape","auto"),"caption":caption,"photo":flow["photo"],"created_at":datetime.now(timezone.utc)}
        try:
            from bot.handlers.filter_watcher import forbidden_match
            async with db.POOL.acquire() as conn:
                matched=await forbidden_match(conn,caption)
            if matched:
                await msg.reply_text("Ada kata yang masuk filter. Ganti pesan dan coba lagi.")
                return True
            from bot.utils.christmas_board_render import render_polaroid
            preview=await asyncio.to_thread(render_polaroid,entry)
            if not await _active(context,uid) or flow_valid(context,"mem_awaiting",msg.chat_id) is not flow:
                context.user_data.pop("mem_awaiting",None)
                await msg.reply_text("Sesi atau akses sudah berakhir.")
                return True
            await context.bot.send_photo(msg.chat_id,InputFile(preview,filename="RUTHLESS_Polaroid.jpg"),caption="Preview polaroid · belum ditempel.")
        except Exception as exc:
            LOGGER.warning("Christmas board preview unavailable: %s",type(exc).__name__)
            await msg.reply_text("Preview belum bisa dibuat. Coba lagi.")
            return True
        flow.update(kind="christmas_board_confirm",caption=caption)
        await edit_tracked_panel(context,msg,
            "<b>Polaroid siap</b>\nTempel untuk muncul di mading anggota. Kiriman lama diganti. Pastikan foto boleh dibagikan; salinan HTML yang diunduh tidak bisa ditarik kembali.",
            keyboard([[("Tempel ke Mading","mem:board:confirm"),("Ganti foto","mem:board:write")]],"mem:board"))
        flow["panel"]=context.user_data.get("ui_panel_msg_id")
        return True
    if flow["kind"]=="christmas_board_confirm":
        await msg.reply_text("Pilih Tempel ke Mading atau Ganti foto di panel.")
        return True
    return False


def _staff_allowed(rec,actual,uid):
    return bool(rec and rec.get("status")=="Active" and actual and (
        (is_owner(uid) and text_access(actual))
        or (actual.status=="creator")
        or (actual.status=="administrator" and (rec.get("hierarchy_level") or 6)<=4)))


async def staff_action(q,context,value,record,actual):
    """Dashboard-only moderation; confirm a particular revision before removal."""
    uid=q.from_user.id
    if not _staff_allowed(record,actual,uid):
        return "Akses moderasi mading tidak tersedia.",keyboard([],"dash:home")
    parts=value.split(":")
    offset=0
    async with db.POOL.acquire() as conn:
        if len(parts)>=4 and parts[2] in {"remove","confirm"}:
            try:
                target=int(parts[3])
                offset=max(0,int(parts[4])) if len(parts)>4 else 0
            except ValueError:
                return "Kiriman tidak tersedia.",keyboard([],"dash:board")
            own=await _own(conn,target)
            if not own:
                return "Kiriman tidak tersedia.",keyboard([],"dash:board")
            revision=int(own["updated_at"].timestamp()*1_000_000)
            if parts[2]=="remove":
                return "Hapus kiriman anggota dari mading terbaru? File yang sudah diunduh tidak dapat ditarik kembali.",keyboard(
                    [[("Hapus","dash:board:confirm:"+str(target)+":"+str(offset)+":"+str(revision))]],f"dash:board:page:{offset}")
            if len(parts)!=6 or parts[5]!=str(revision):
                return "Kiriman sudah berubah. Periksa kembali.",keyboard([],f"dash:board:page:{offset}")
            result=await conn.execute("DELETE FROM christmas_board WHERE event_year=$1 AND user_id=$2 AND updated_at=$3",YEAR,target,own["updated_at"])
            return ("Kiriman dihapus." if result!="DELETE 0" else "Kiriman sudah berubah.",keyboard([],f"dash:board:page:{offset}"))
        if len(parts)==4 and parts[2]=="page":
            try:offset=max(0,int(parts[3]))
            except ValueError:offset=0
        rows=await conn.fetch("""SELECT b.user_id,u.display_name FROM christmas_board b JOIN users u ON u.id=b.user_id
            WHERE event_year=$1 ORDER BY b.created_at,b.user_id LIMIT 7 OFFSET $2""",YEAR,offset)
    btns=[[("Hapus · "+r["display_name"][:30],f"dash:board:remove:{r['user_id']}:{offset}")] for r in rows[:6]]
    nav=[]
    if offset:nav.append(("Sebelumnya",f"dash:board:page:{max(0,offset-6)}"))
    if len(rows)>6:nav.append(("Berikutnya",f"dash:board:page:{offset+6}"))
    if nav:btns.append(nav)
    return ("<b>Moderasi mading</b>\nPilih kiriman yang perlu dihapus." if rows else "Belum ada kiriman.",keyboard(btns,"dash:home"))
