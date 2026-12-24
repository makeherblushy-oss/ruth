"""Unsent: member-only anonymous channel posts, no staff approval queue."""
import html
import io
import logging
import re
import secrets
from time import monotonic
from urllib.parse import urlsplit

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as K
from telegram.error import BadRequest, Forbidden
from bot import database as db
from bot.config import settings
from bot.lifecycle import registration_block_reason
from bot.handlers.christmas import seasonal
from bot.utils.panel_flow import keyboard, valid_panel
from bot.utils.permissions import get_member_record
from bot.utils.ui_helper import smart_render, edit_tracked_panel

log=logging.getLogger(__name__)
CATEGORIES={"someone":"To Someone","thanks":"Appreciation","night":"Late Night","random":"Random",
            "christmas":"Christmas · untuk semua","christmas_someone":"Christmas · To Someone"}
CHRISTMAS_CATEGORIES={"christmas","christmas_someone"}
REGULAR_CATEGORIES=set(CATEGORIES)-CHRISTMAS_CATEGORIES
EVENT_CLOSED="Christmas Unsent sudah selesai. Draft tidak diterbitkan."


def christmas_draft(d):
    return bool(d and d.get("category") in CHRISTMAS_CATEGORIES)


def needs_recipient(d):
    return d.get("category") in {"someone","christmas_someone"}


def draft_home(d):
    return "mf:christmas" if christmas_draft(d) and seasonal() else "mf:home"
KEY="unsent_draft"
LIMIT=10*1024*1024
DRAFT_TTL=900

def channel_id(value):
    if re.fullmatch(r"-100\d+",value or ""): return int(value)
    if re.fullmatch(r"@[A-Za-z0-9_]{5,32}",value or ""): return value
    return None

def join_url(value):
    try:
        p=urlsplit(value)
        if p.scheme=="https" and p.netloc=="t.me" and p.path and not p.username and not p.password:
            return value
    except ValueError: pass
    return None

def music_url(value):
    try:
        p=urlsplit(value.strip())
        if p.scheme!="https" or p.username or p.password or p.port or p.netloc.lower() not in {
            "open.spotify.com","music.youtube.com","www.youtube.com","youtube.com","youtu.be"}:
            return None
        if not p.path or p.path=="/" or len(value)>500 or any(c.isspace() for c in value):return None
        return value.strip()
    except ValueError:return None

async def gate(bot,uid):
    """Check each membership independently and keep both configured join links visible."""
    if db.POOL is None:return None,"Database belum siap. Coba lagi nanti.",[]
    rec=await get_member_record(uid)
    if not rec or rec["status"]!="Active":
        return None,"Member belum aktif. Selesaikan verifikasi grup atau cek /check.",[]
    refs=(settings.main_group_id,channel_id(settings.main_channel_id),channel_id(settings.menfess_channel_id))
    if not refs[1] or not refs[2]:
        return None,"Unsent belum dibuka. Staff masih menyiapkan channel.",[]
    labels=("Grup utama","Channel utama","Channel Unsent")
    invites=(settings.main_group_url,settings.main_channel_url,settings.menfess_channel_url)
    try:me=await bot.get_me()
    except Exception:me=None
    groups=[];states=[];urls=[]
    for i,(label,ref,invite) in enumerate(zip(labels,refs,invites)):
        g=None;state="Belum bisa dicek"
        url=join_url(invite) or (f"https://t.me/{ref[1:]}" if isinstance(ref,str) and ref.startswith("@") else None)
        try:
            g=await bot.get_chat(ref)
            if getattr(g,"username",None) and not url:url=f"https://t.me/{g.username}"
            if (i==0 and g.type not in ("group","supergroup")) or (i>0 and g.type!="channel"):
                state="Konfigurasi tidak valid"
            elif not me:
                state="Belum bisa dicek"
            else:
                rights=await bot.get_chat_member(g.id,me.id)
                if rights.status not in ("administrator","creator") or (i==2 and rights.status!="creator" and not getattr(rights,"can_post_messages",False)):
                    state="Bot belum punya izin admin"
                else:
                    member=await bot.get_chat_member(g.id,uid)
                    if i==0:
                        reason=await registration_block_reason(member,uid)
                        state={None:"Terverifikasi","not_member":"Belum join","pending_verification":"Verifikasi belum selesai","muted":"Akses dibatasi"}[reason]
                    elif member.status in ("member","administrator","creator"):state="Terverifikasi"
                    elif member.status in ("restricted","kicked"):state="Akses dibatasi"
                    else:state="Belum subscribe"
        except Exception:
            log.warning("Unsent membership unavailable for %s",label)
        groups.append(g);states.append(state);urls.append(url)
    actual_groups=[g for g in groups if g is not None]
    if len({g.id for g in actual_groups})!=len(actual_groups) or "Konfigurasi tidak valid" in states:
        return None,"Konfigurasi channel Unsent belum valid. Hubungi staff.",[]
    links=[];channel_links=[]
    missing_link=False
    for i,(label,state,url) in enumerate(zip(labels,states,urls)):
        if i==0 and state=="Terverifikasi":continue
        if url:
            icon="✅ " if state=="Terverifikasi" else "➕ " if state.startswith("Belum join") or state.startswith("Belum subscribe") else ""
            btn=B(icon+label,url=url)
            if i==0:links.append([btn])
            else:channel_links.append(btn)
        elif state!="Terverifikasi":missing_link=True
    if channel_links:links.append(channel_links)
    if any(s!="Terverifikasi" for s in states):
        checklist="\n".join(f"{'✅' if state=='Terverifikasi' else '❌' if state.startswith('Belum join') or state.startswith('Belum subscribe') else '⚠️'} {label}: {state}" for label,state in zip(labels,states))
        if any(state not in ("Terverifikasi","Belum join","Belum subscribe") for state in states):
            heading="Keanggotaan belum bisa diverifikasi.\n"
            footer="\n\nHubungi staff jika izin bot atau channel bermasalah."
        else:
            heading="Lengkapi akses terlebih dahulu.\n"
            footer="\n\nBuka channel, subscribe, lalu tekan Cek ulang."
        if missing_link:footer+="\nLink private belum tersedia; hubungi staff."
        return None,heading+"\n"+checklist+footer,links
    return groups[2],None,links

def blocked_menu(links,retry="mf:home"):
    return K([*links,[B("Cek ulang",callback_data=retry)],[B("Kirimanku",callback_data="mf:history")],[B("Kembali",callback_data="mem:home")]])

def home_panel(ch,links=()):
    # Join links and verification status belong ONLY on blocked_menu.
    rows=[[B("Tulis menfess",callback_data="mf:new")],[B("Kirimanku",callback_data="mf:history")],
          [B("Kembali",callback_data="mem:home")]]
    return ("<b>RUTHLESS / UNSENT</b>\nAda yang belum sempat lu bilang?\n\n"
            "Kirim pesan anonim. Foto dan lagu opsional. Hindari data pribadi dalam pesan/media.\n"
            "Identitas pengirim hanya dapat diaudit operator/pemilik grup jika ada laporan.\n"
            "Draft sementara: 15 menit sejak perubahan terakhir, hilang saat bot restart.",K(rows))



def christmas_panel(d=None):
    if not seasonal():
        text,kb=home_panel(None)
        return "Christmas Unsent sudah selesai.\n\n"+text,kb
    rows=[]
    if d:rows.append([("Lanjut draft","mf:draft")])
    rows.extend([[("Tulis ucapan Natal","mf:christmas_new")],
                 [("Kirimanku","mf:history")]])
    return ("<b>RUTHLESS / CHRISTMAS UNSENT</b> 🎄\n"
            "24–25 Desember 2026 · WIB\n\n"
            "Sampaikan ucapan Natal untuk semua atau satu member, secara anonim. "
            "Foto dan lagu opsional.\nDraft sementara: 15 menit.",keyboard(rows,"mem:christmas"))


def expired_christmas_panel():
    return EVENT_CLOSED+"\nSimpan isi draft dan ubah menjadi menfess biasa, atau hapus.",keyboard(
        [[("Ubah ke menfess biasa","mf:regularize")],[("Hapus draft","mf:discard")]],"mf:home")


async def resolve_recipient(bot,sender_id,value):
    """Resolve a current RP member from their public Telegram handle, never arbitrary IDs."""
    value=(value or "").strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,32}",value):return None
    async with db.POOL.acquire() as conn:
        rows=await conn.fetch("""SELECT u.telegram_id FROM users u JOIN memberships m ON m.user_id=u.id
            WHERE lower(u.username)=lower($1) AND m.status='Active' AND u.telegram_id!=$2 LIMIT 8""",value,sender_id)
    for row in rows:
        try:
            target=await bot.get_chat_member(settings.main_group_id,row["telegram_id"])
            username=getattr(target.user,"username",None)
            if username and username.casefold()==value.casefold() and not await registration_block_reason(target,row["telegram_id"]):
                return {"id":row["telegram_id"],"username":username}
        except Exception:continue
    return None


def draft(context):
    d=context.user_data.get(KEY)
    if not d or d.get("expires",0)<monotonic():
        context.user_data.pop(KEY,None);return None
    return d

def fresh(context,christmas=False):
    context.user_data.pop("mem_awaiting",None);context.user_data.pop("admin_awaiting",None)
    d={"key":secrets.token_hex(12),"expires":monotonic()+DRAFT_TTL,"category":"christmas" if christmas else "random","body":"","photo":None,"audio":None,"song":None,"recipient":None}
    context.user_data[KEY]=d
    return d

def categories(back="mf:home",christmas=False):
    if christmas:
        return keyboard([[("Untuk semua","mf:cat:christmas"),("To Someone","mf:cat:christmas_someone")]],back)
    return keyboard([[("To Someone","mf:cat:someone"),("Appreciation","mf:cat:thanks")],
                     [("Late Night","mf:cat:night"),("Random","mf:cat:random")]],back)

def summary(d):
    target=d.get("recipient")
    recipient_line=("\nUntuk: @"+html.escape(target["username"]) if target else "\nUntuk: belum dipilih") if needs_recipient(d) else ""
    return (f"<b>{CATEGORIES[d['category']]}</b>"+recipient_line+"\n"+
        (html.escape(d["body"]) if d["body"] else "<i>Belum ada pesan.</i>")+
        "\n\nFoto: "+("terlampir" if d["photo"] else "opsional")+
        "\nLagu: "+("tautan" if d["song"] else "audio terlampir" if d["audio"] else "opsional")+
        "\nAnonim · langsung terbit setelah konfirmasi.\nDraft sementara · 15 menit, tidak bertahan saat restart.")

def draft_keyboard(d):
    if christmas_draft(d) and not seasonal():return expired_christmas_panel()[1]
    rows=[[("Ubah teks" if d["body"] else "Tulis teks","mf:edit:body"),("Kategori","mf:category")]]
    if needs_recipient(d):rows.append([("Ubah penerima" if d.get("recipient") else "Pilih penerima","mf:edit:recipient")])
    rows.append([("Tambah foto" if not d["photo"] else "Ganti foto","mf:edit:photo"),
                 ("Tambah lagu" if not (d["audio"] or d["song"]) else "Ganti lagu","mf:edit:song")])
    clear=[]
    if d["photo"]:clear.append(("Hapus foto","mf:clear:photo"))
    if d["song"] or d["audio"]:clear.append(("Hapus lagu","mf:clear:song"))
    if clear:rows.append(clear)
    rows.append([("Preview & kirim","mf:preview"),("Hapus draft","mf:discard")])
    return keyboard(rows,draft_home(d))

BODY_PROMPT="<b>Tulis menfess</b>\nKetik pesan langsung, atau kirim satu foto dengan caption. Lagu bisa ditambah setelahnya. Maksimum 600 karakter."
CHRISTMAS_BODY_PROMPT="<b>Tulis ucapan Natal</b> 🎄\nKetik ucapan atau kirim satu foto ber-caption. Lagu bisa ditambah sesudahnya. Maksimum 600 karakter."
RECIPIENT_PROMPT="<b>To Someone</b>\nKetik @username member yang dituju. Username penerima tampil di channel; identitas pengirim tetap anonim."

def body_prompt(d):
    return CHRISTMAS_BODY_PROMPT if christmas_draft(d) else BODY_PROMPT


async def clear_preview(context,chat_id):
    """Remove the extra private photo used for a two-item preview, never a public post."""
    photo=context.user_data.pop("unsent_preview_photo",None)
    if photo and photo[0]==chat_id:
        try:await context.bot.delete_message(chat_id=chat_id,message_id=photo[1])
        except Exception:pass


async def history_panel(uid):
    """Own delivery history is safe in PM even after unsubscribe or lost access."""
    if db.POOL is None:
        return "Riwayat belum bisa dibuka. Coba lagi nanti.",keyboard([], "mf:home")
    try:
        async with db.POOL.acquire() as conn:
            rows=await conn.fetch("""SELECT id,category,status,channel_id,message_id,audio_message_id
                FROM menfess_posts WHERE telegram_id=$1 ORDER BY id DESC LIMIT 8""",uid)
    except Exception:
        return "Riwayat belum bisa dibuka. Coba lagi nanti.",keyboard([], "mf:home")
    states={"sent":"Terbit","failed":"Gagal","partial":"Sebagian terbit",
            "uncertain":"Belum pasti","sending":"Belum pasti"}
    lines=[];buttons=[]
    for r in rows:
        lines.append(f"MF-{r['id']:04d} · {CATEGORIES.get(r['category'],'Unsent')} · {states.get(r['status'],'Belum pasti')}")
        row=[]
        primary=post_url(r["channel_id"],r["message_id"])
        secondary=post_url(r["channel_id"],r["audio_message_id"])
        if primary:row.append(B(f"Buka MF-{r['id']:04d}",url=primary))
        if secondary and secondary!=primary:row.append(B("Soundtrack",url=secondary))
        if row:buttons.append(row)
    text="<b>Kirimanku</b>\n"+("\n".join(lines) or "Belum ada kiriman.")
    if any(r["status"] in ("partial","uncertain","sending") for r in rows):
        text+="\n\nJangan kirim ulang status belum pasti. Jika perlu bantuan operator, gunakan kode kiriman di PM."
    return text,K([*buttons,[B("Kembali",callback_data="mf:home")]])


async def cmd(update,context,christmas=False):
    if not update.message or not update.effective_user:return
    if update.effective_chat.type!="private":
        me=await context.bot.get_me()
        await update.message.reply_text("Menfess hanya di chat pribadi.",reply_markup=K([[B("Buka bot",url=f"https://t.me/{me.username}")]]))
        return
    d=draft(context)
    await clear_preview(context,update.message.chat_id)
    if d:
        d.pop("input",None);d.pop("previewed",None)
    context.user_data.pop("mem_awaiting",None);context.user_data.pop("admin_awaiting",None)
    ch,err,links=await gate(context.bot,update.effective_user.id)
    if err:
        text,kb=err,blocked_menu(links,"mf:christmas" if christmas and seasonal() else "mf:home")
    elif christmas and seasonal():
        text,kb=christmas_panel(d)
    else:
        text,kb=home_panel(ch,links)
        if christmas:text="Christmas Unsent sudah selesai.\n\n"+text
        if d:kb=K([[B("Lanjut draft",callback_data="mf:draft")],*kb.inline_keyboard])
    sent=await update.message.reply_text(text,parse_mode="HTML",reply_markup=kb)
    context.user_data.update(ui_panel_msg_id=sent.message_id,ui_panel_chat_id=sent.chat_id)

async def handle_input(update,context):
    old=context.user_data.get(KEY)
    d=draft(context);msg=update.message
    if not msg or update.effective_chat.type!="private":return False
    if (not d and old and old.get("input") and old.get("panel")==context.user_data.get("ui_panel_msg_id")
            and context.user_data.get("ui_panel_chat_id")==msg.chat_id):
        await clear_preview(context,msg.chat_id)
        await msg.reply_text("Draft Unsent sudah habis (15 menit). Buka /menfess untuk menulis lagi.")
        return True
    if not d or not d.get("input"):return False
    if context.user_data.get("ui_panel_chat_id")!=msg.chat_id or d.get("panel")!=context.user_data.get("ui_panel_msg_id"):
        d.pop("input",None);return False
    kind=d["input"];text=(msg.text or "").strip()
    rec=await get_member_record(update.effective_user.id)
    if not rec or rec["status"]!="Active":
        context.user_data.pop(KEY,None);await msg.reply_text("Akses member tidak aktif.");return True
    error=None
    if kind=="recipient":
        recipient=await resolve_recipient(context.bot,update.effective_user.id,text)
        if not recipient:error="Username member aktif tidak ditemukan atau sudah berubah. Minta member tersebut membuka /start untuk menyegarkan username, lalu coba lagi."
        else:
            d["recipient"]=recipient
            if not d["body"]:
                d["input"]="body";d["expires"]=monotonic()+DRAFT_TTL
                await edit_tracked_panel(context,msg,body_prompt(d),keyboard([],"mf:draft"))
                d["panel"]=context.user_data.get("ui_panel_msg_id")
                return True
    elif kind=="body":
        photo=msg.photo
        body=(msg.caption or "").strip() if photo else text
        if not body or len(body.encode("utf-16-le"))//2>600:error="Tulis pesan atau foto dengan caption 1–600 karakter."
        elif photo and ((photo[-1].file_size or 0)>LIMIT or msg.media_group_id):
            error="Pilih satu foto maksimal 10 MB."
        else:
            d["body"]=body
            if photo:d["photo"]=photo[-1].file_id
    elif kind=="photo":
        if not msg.photo:error="Kirim satu foto sebagai foto Telegram, bukan dokumen."
        elif (msg.photo[-1].file_size or 0)>LIMIT:error="Foto maksimal 10 MB."
        elif msg.media_group_id:error="Pilih satu foto saja."
        else:d["photo"]=msg.photo[-1].file_id
    elif kind=="song":
        if msg.audio:
            a=msg.audio
            if not a.file_size or a.file_size>LIMIT or a.mime_type not in ("audio/mpeg","audio/mp4","audio/x-m4a"):
                error="Kirim MP3/M4A maksimal 10 MB atau link Spotify/YouTube."
            else:d["audio"]=a.file_id;d["song"]=None
        elif music_url(text):d["song"]=music_url(text);d["audio"]=None
        else:error="Kirim link Spotify/YouTube yang valid atau file MP3/M4A."
    if error:
        await msg.reply_text(error);return True
    d.pop("input",None);d.pop("previewed",None);d["expires"]=monotonic()+DRAFT_TTL
    await edit_tracked_panel(context,msg,summary(d),draft_keyboard(d))
    return True

def unsent_bot_link(username,christmas=False):
    if username and re.fullmatch(r"[A-Za-z0-9_]{1,32}",username):
        return f"https://t.me/{username}?start={'unsent_christmas' if christmas else 'unsent'}"
    return None


def post_text(d,pid=None,bot_username=None):
    """Public editorial caption; the internal audit ID never appears on channel."""
    target=d.get("recipient")
    if christmas_draft(d):
        header="🎄 <b>CHRISTMAS / UNSENT</b>\n"
        if needs_recipient(d) and target:header+=f"Untuk: @{html.escape(target['username'])}\n"
        header+="\n"
    elif needs_recipient(d) and target:
        header=f"<b>To:</b> @{html.escape(target['username'])}\n\n"
    elif d["category"] in ("thanks","night"):
        header=f"<b>{CATEGORIES[d['category']]}</b>\n\n"
    else:
        header=""
    link=unsent_bot_link(bot_username,christmas_draft(d))
    footer=(f'<i>Send yours via <a href="{link}">@{html.escape(bot_username)}</a>.</i>'
        if link else "<i>Send yours via Ruthless.</i>")
    return header+html.escape(d["body"])+"\n\n"+footer

async def prepare_audio(bot,file_id):
    """Remove common embedded MP3/M4A tags; do not reuse original filename or audio metadata."""
    if not file_id:return None
    import mutagen
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4
    f=await bot.get_file(file_id)
    raw=bytes(await f.download_as_bytearray())
    if len(raw)>LIMIT:raise ValueError("audio too large")
    buf=io.BytesIO(raw)
    media=mutagen.File(buf)
    if not isinstance(media,(MP3,MP4)):raise ValueError("audio format invalid")
    media.delete(buf)
    buf.seek(0)
    buf.name="soundtrack.mp3" if isinstance(media,MP3) else "soundtrack.m4a"
    return buf

async def reserve(uid,d,ch):
    """Serialize per sender and make every draft one-shot, including ambiguous failures."""
    async with db.POOL.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)",uid)
            old=await conn.fetchrow("SELECT id,status FROM menfess_posts WHERE request_key=$1 AND telegram_id=$2",d["key"],uid)
            if old:return None,f"Kiriman MF-{old['id']:04d} sudah diproses ({old['status']}). Cek Kirimanku."
            active=await conn.fetchval("""SELECT count(*) FROM menfess_posts WHERE telegram_id=$1 AND created_at>NOW()-INTERVAL '24 hours' AND status!='failed'""",uid)
            recent=await conn.fetchval("""SELECT EXISTS(SELECT 1 FROM menfess_posts WHERE telegram_id=$1 AND created_at>NOW()-INTERVAL '60 seconds')""",uid)
            if active>=5 or recent:return None,"Batas kiriman: 5 per 24 jam, jeda 60 detik. Coba lagi nanti."
            pid=await conn.fetchval("""INSERT INTO menfess_posts(request_key,telegram_id,category,channel_id) VALUES($1,$2,$3,$4) RETURNING id""",d["key"],uid,d["category"],ch.id)
            return pid,None

async def blocked_word(body):
    """Use the group filter's configured level, enable switch, and matcher."""
    from bot.handlers.filter_watcher import forbidden_match
    async with db.POOL.acquire() as conn:
        return await forbidden_match(conn,body) is not None


async def save_delivery(pid,state,message_id=None,audio_id=None,finished=True):
    """Persist observed IDs, preserving any IDs already recorded."""
    async with db.POOL.acquire() as conn:
        await conn.execute("""UPDATE menfess_posts SET status=$2,
            message_id=COALESCE($3,message_id),audio_message_id=COALESCE($4,audio_message_id),
            finished_at=CASE WHEN $5 THEN NOW() ELSE NULL END WHERE id=$1""",
            pid,state,message_id,audio_id,finished)


async def publish(bot,uid,d,ch):
    if christmas_draft(d) and not seasonal():return EVENT_CLOSED
    if not d["body"].strip() or len(d["body"].encode("utf-16-le"))//2>600:return "Isi teks menfess 1–600 karakter dahulu."
    try:
        if await blocked_word(d["body"]):
            return "Ada kata yang masuk filter Ruthless. Ubah pesan sebelum kirim."
    except Exception:
        return "Database belum bisa memeriksa filter. Coba lagi."
    try:audio=await prepare_audio(bot,d["audio"])
    except Exception:return "Audio tidak bisa diproses. Ganti dengan tautan Spotify/YouTube."
    try:
        # Recheck membership at publication after preparing media.
        try:
            ch,err,_=await gate(bot,uid)
            if err:return err
            if needs_recipient(d):
                target=d.get("recipient")
                actual=await resolve_recipient(bot,uid,target["username"]) if target else None
                if not actual or actual["id"]!=target["id"]:
                    return "Penerima tidak valid atau username berubah. Pilih penerima lagi."
                d["recipient"]=actual
        except Exception:return "Database belum bisa memeriksa keanggotaan. Coba lagi."
        if christmas_draft(d) and not seasonal():return EVENT_CLOSED
        try:
            pid,err=await reserve(uid,d,ch)
        except Exception:
            # The reservation transaction may already have committed. Never
            # encourage a fresh send while the result is unknown.
            log.warning("Unsent reservation could not be confirmed")
            return "Penyimpanan belum bisa dipastikan. Cek Kirimanku sebelum mengirim lagi."
        if err:return err
        post=None;audio_id=None;state="uncertain";cleanup_failed=False
        combined=bool(audio and d["photo"])
        try:
            me=await bot.get_me()
            # Event can end during membership or reservation work. Never initiate
            # a Christmas publication outside its window. The old key remains
            # accounted for and a fresh key is used only with explicit conversion.
            live=seasonal()
            if christmas_draft(d) and not live:
                await save_delivery(pid,"failed")
                d["key"]=secrets.token_hex(12)
                return EVENT_CLOSED
            buttons=[]
            if d["song"]:buttons.append(B("Dengarkan",url=d["song"]))
            bot_link=unsent_bot_link(getattr(me,"username",None),christmas_draft(d))
            if bot_link:buttons.append(B("🎄 Kirim menfess" if live else "Kirim menfess",url=bot_link))
            kb=K([buttons]) if buttons else None
            caption=post_text(d,pid,getattr(me,"username",None))
            if d["photo"]:
                # Start with a complete readable post. A timeout/crash between
                # photo and soundtrack must never leave a contextless photo.
                # Move text/buttons to the audio message once it is confirmed.
                post=await bot.send_photo(ch.id,d["photo"],caption=caption,parse_mode="HTML",reply_markup=kb)
            elif audio:
                post=await bot.send_audio(ch.id,audio,caption=caption,title="Soundtrack",performer="Ruthless / Unsent",parse_mode="HTML",reply_markup=kb)
            else:
                post=await bot.send_message(ch.id,caption,parse_mode="HTML",reply_markup=kb,disable_web_page_preview=True)
            # Persist the primary ID before making any secondary API call.
            await save_delivery(pid,"partial" if combined else "sent",post.message_id,finished=not combined)
            if combined:
                track=await bot.send_audio(ch.id,audio,title="Soundtrack",performer="Ruthless / Unsent",
                    caption=caption,parse_mode="HTML",reply_markup=kb,reply_to_message_id=post.message_id)
                audio_id=track.message_id
                await save_delivery(pid,"sent",post.message_id,audio_id,finished=True)
                # Only remove the staged caption after audio and its ID are
                # durably confirmed. Failure here is cosmetic, not a resend.
                try:
                    await bot.edit_message_caption(chat_id=ch.id,message_id=post.message_id,
                        caption="",reply_markup=K([]))
                except Exception:
                    cleanup_failed=True
                    log.warning("Unsent staged caption remains for MF-%s",pid)
            state="sent"
        except (BadRequest,Forbidden):
            # Definite Telegram rejection: the known photo already has text.
            state="partial" if post and combined else "failed" if post is None else "uncertain"
        except Exception:
            state="uncertain"
            log.warning("Unsent delivery uncertain for MF-%s",pid)
        # Successful sends are already durably recorded. Only error outcomes
        # need a final checkpoint; preserve earlier IDs if this write fails.
        if state!="sent":
            try:
                await save_delivery(pid,state,getattr(post,"message_id",None),audio_id)
            except Exception:
                log.warning("Unsent final status could not be persisted for MF-%s",pid)
                state="uncertain"
        if state=="sent":
            return f"<b>Menfess terbit</b>\nMF-{pid:04d} · {CATEGORIES[d['category']]}" + (
                "\nTeks cadangan pada foto mungkin masih terlihat. Tidak perlu kirim ulang."
                if cleanup_failed else "")
        if state=="partial":
            return f"MF-{pid:04d} terbit, tetapi soundtrack tambahan gagal. Jangan kirim ulang."
        if state=="failed":
            return f"MF-{pid:04d} gagal diterbitkan. Cek akses bot dan data kiriman."
        if post and combined:
            return f"MF-{pid:04d}: foto dan teks sudah terbit, status soundtrack atau pencatatan belum bisa dipastikan. Cek Kirimanku; jangan kirim ulang."
        return f"MF-{pid:04d} belum bisa dipastikan. Cek channel dan Kirimanku sebelum mengirim lagi."
    finally:
        if audio:audio.close()


def post_url(chid,mid):
    if str(chid).startswith("-100") and mid:return f"https://t.me/c/{str(chid)[4:]}/{mid}"
    return None

async def callback(update,context):
    q=update.callback_query
    if not q or not valid_panel(q,context):
        if q:await q.answer("Buka /menfess di PM.",show_alert=True)
        return
    await q.answer()
    uid=q.from_user.id
    context.user_data.pop("mem_awaiting",None);context.user_data.pop("admin_awaiting",None)
    action=q.data
    await clear_preview(context,q.message.chat_id)
    d=draft(context)
    if d:
        d.pop("input",None)
        if not action.startswith("mf:send:"):d.pop("previewed",None)
    # Viewing one's own history never requires current subscription or a live
    # channel lookup. All mutation and publication actions still use the gate.
    if action=="mf:history":
        text,kb=await history_panel(uid)
        await smart_render(q,context,text,kb)
        return
    if action=="mf:discard_confirm":
        context.user_data.pop(KEY,None)
        d=None
        action="mf:home"
    ch,err,links=await gate(context.bot,uid)
    if err:
        retry="mf:christmas" if seasonal() and (action.startswith("mf:christmas") or christmas_draft(d)) else "mf:home"
        await smart_render(q,context,err,blocked_menu(links,retry));return
    if action.startswith("mf:christmas") and not seasonal():
        text,kb=home_panel(ch,links)
        text="Christmas Unsent sudah selesai.\n\n"+text
        if d:kb=K([[B("Lanjut draft",callback_data="mf:draft")],*kb.inline_keyboard])
    elif action=="mf:christmas":
        text,kb=christmas_panel(d)
    elif action=="mf:home":
        text,kb=home_panel(ch,links)
        if d:kb=K([[B("Lanjut draft",callback_data="mf:draft")],*kb.inline_keyboard])
    elif action in ("mf:new","mf:christmas_new","mf:discard"):
        is_christmas=action=="mf:christmas_new"
        back="mf:christmas" if is_christmas else "mf:home"
        if d:
            confirm={"mf:new":"mf:new_confirm","mf:christmas_new":"mf:christmas_new_confirm",
                     "mf:discard":"mf:discard_confirm"}[action]
            text="Draft lama belum dikirim. Hapus draft ini?"
            kb=keyboard([[("Ya, hapus draft",confirm),("Lanjut draft","mf:draft")]],back)
        elif action!="mf:discard":
            d=fresh(context,is_christmas)
            text="<b>Christmas Unsent</b> 🎄\nUcapan untuk siapa?" if is_christmas else "<b>Unsent</b>\nPilih kategori pesan."
            kb=categories(back,christmas=is_christmas)
        else:
            text,kb=home_panel(ch,links)
    elif action in ("mf:new_confirm","mf:christmas_new_confirm"):
        is_christmas=action=="mf:christmas_new_confirm"
        d=fresh(context,is_christmas)
        text="<b>Christmas Unsent</b> 🎄\nUcapan untuk siapa?" if is_christmas else "<b>Unsent</b>\nPilih kategori pesan."
        kb=categories(draft_home(d),christmas=is_christmas)
    elif not d:
        text="Draft habis atau bot baru dimulai ulang. Tulis menfess lagi.";kb=keyboard([[("Tulis menfess","mf:new")]],"mf:home")
    elif action=="mf:regularize" and christmas_draft(d) and not seasonal():
        # Keep the user's original text, photo, soundtrack and recipient.
        d["category"]="someone" if needs_recipient(d) else "random"
        d["expires"]=monotonic()+DRAFT_TTL
        text=summary(d);kb=draft_keyboard(d)
    elif christmas_draft(d) and not seasonal():
        text,kb=expired_christmas_panel()
    elif action.startswith("mf:cat:") and action.split(":")[-1] in (CHRISTMAS_CATEGORIES if christmas_draft(d) else REGULAR_CATEGORIES):
        category=action.split(":")[-1];d["category"]=category;d["expires"]=monotonic()+DRAFT_TTL
        if not needs_recipient(d):d["recipient"]=None
        if needs_recipient(d) and not d.get("recipient"):
            d["input"]="recipient";d["panel"]=q.message.message_id;text=RECIPIENT_PROMPT;kb=keyboard([],"mf:draft")
        elif not d["body"]:
            d["input"]="body";d["panel"]=q.message.message_id;text=body_prompt(d);kb=keyboard([],"mf:draft")
        else:text=summary(d);kb=draft_keyboard(d)
    elif action=="mf:category":
        text="Pilih kategori.";kb=categories("mf:draft",christmas=christmas_draft(d))
    elif action.startswith("mf:edit:") and action.split(":")[-1] in ("body","photo","song","recipient"):
        kind=action.split(":")[-1];d["input"]=kind;d["panel"]=q.message.message_id
        text={"body":body_prompt(d),"recipient":RECIPIENT_PROMPT,
              "photo":"Kirim satu foto. Pastikan tidak ada identitas yang tidak ingin dipublikasikan.",
              "song":"Kirim link Spotify/YouTube atau satu MP3/M4A maksimal 10 MB yang boleh dibagikan."}[kind]
        kb=keyboard([],"mf:draft")
    elif action in ("mf:clear:photo","mf:clear:song"):
        d["expires"]=monotonic()+DRAFT_TTL
        if action.endswith("photo"):d["photo"]=None
        else:d["song"]=None;d["audio"]=None
        text=summary(d);kb=draft_keyboard(d)
    elif action=="mf:preview":
        if needs_recipient(d) and not d.get("recipient"):text="Pilih @username penerima dahulu.";kb=draft_keyboard(d)
        elif not d["body"]:text="Isi teks dahulu.";kb=draft_keyboard(d)
        else:
            me=await context.bot.get_me()
            text="<b>Preview · belum terbit</b>\n\n"+post_text(d,bot_username=getattr(me,"username",None))

            rows=[]
            if d["song"]:rows.append([B("Dengarkan",url=d["song"])])
            rows.extend([[B("Terbitkan sekarang",callback_data=f"mf:send:{d['key']}"),B("Edit lagi",callback_data="mf:draft")],[B("Kembali",callback_data=draft_home(d))]])
            kb=K(rows)
            # Render actual media in private preview; no channel interaction yet.
            if d["photo"] or d["audio"]:
                try:
                    if d["photo"] and d["audio"]:
                        # Same two-piece order as the public post, both private.
                        preview_audio=await prepare_audio(context.bot,d["audio"])
                        try:
                            pic=await context.bot.send_photo(q.message.chat_id,d["photo"],caption="Preview foto · belum terbit")
                            context.user_data["unsent_preview_photo"]=(q.message.chat_id,pic.message_id)
                            sent=await context.bot.send_audio(q.message.chat_id,preview_audio,caption=text,parse_mode="HTML",
                                title="Soundtrack",performer="Ruthless / Unsent",reply_markup=kb,reply_to_message_id=pic.message_id)
                        finally:
                            preview_audio.close()
                    elif d["photo"]:
                        sent=await context.bot.send_photo(q.message.chat_id,d["photo"],caption=text,parse_mode="HTML",reply_markup=kb)
                    else:
                        preview_audio=await prepare_audio(context.bot,d["audio"])
                        try:
                            sent=await context.bot.send_audio(q.message.chat_id,preview_audio,caption=text,parse_mode="HTML",
                                title="Soundtrack",performer="Ruthless / Unsent",reply_markup=kb)
                        finally:
                            preview_audio.close()
                    context.user_data.update(ui_panel_msg_id=sent.message_id,ui_panel_chat_id=sent.chat_id)
                    d["previewed"]=True
                    try:await q.message.delete()
                    except Exception:pass
                    return
                except Exception:
                    await clear_preview(context,q.message.chat_id)
                    text="Lampiran belum bisa dipreview. Ganti lampiran atau coba lagi."
                    kb=draft_keyboard(d)
            else:d["previewed"]=True
    elif action==f"mf:send:{d['key']}" and d.get("previewed"):
        if not d.get("body"):text="Isi teks dahulu.";kb=draft_keyboard(d)
        else:
            d.pop("previewed",None)
            # A click is explicit publication authorization; never forward user message.
            text=await publish(context.bot,uid,d,ch)
            # Preserve draft if validation failed, otherwise one-shot token is reserved.
            if text.startswith(EVENT_CLOSED):
                text,kb=expired_christmas_panel()
            elif text.startswith(("Isi teks","Ada kata","Audio tidak","Lengkapi akses","Keanggotaan","Batas","Bot belum","Konfigurasi","Member belum","Unsent belum","Grup utama","Channel utama","Channel Unsent","Database belum","Penerima")):
                kb=keyboard([[("Edit lagi","mf:draft")]],"mf:home")
            else:
                context.user_data.pop(KEY,None)
                next_action="mf:christmas_new" if christmas_draft(d) and seasonal() else "mf:new"
                kb=keyboard([[("Kirimanku","mf:history"),("Tulis lagi",next_action)]],draft_home(d))
    else:
        text=summary(d);kb=draft_keyboard(d)
    msg=await smart_render(q,context,text,kb)
    if d and d.get("input") and msg:d["panel"]=msg.message_id

def post_reference(value):
    """Parse a Telegram post link without fetching arbitrary URLs."""
    try:
        p=urlsplit(value)
        if p.scheme!="https" or p.netloc!="t.me":return None
        parts=p.path.strip("/").split("/")
        if len(parts)==3 and parts[0]=="s":parts=parts[1:]
        if not parts or not re.fullmatch(r"[1-9][0-9]{0,15}",parts[-1]):return None
        mid=int(parts[-1])
        if len(parts)==3 and parts[0]=="c" and re.fullmatch(r"[1-9][0-9]{0,15}",parts[1]):
            chat_id=int("-100"+parts[1])
            return (chat_id,mid) if chat_id>=-(2**63) else None
        if len(parts)==2 and re.fullmatch(r"[A-Za-z0-9_]{1,32}",parts[0]):
            return "@"+parts[0],mid
    except (ValueError,TypeError):pass
    return None


async def audit_cmd(update,context):
    """Operator/group owner only; resolve sender by post link or old internal code."""
    from bot.moderation_service import can_manage_mute
    if not update.message or update.effective_chat.type!="private":return
    if not await can_manage_mute(context.bot,update.effective_user.id):
        await update.message.reply_text("Audit Unsent hanya untuk operator/pemilik grup.");return
    raw=context.args[0] if context.args else ""
    token=raw.upper().removeprefix("MF-")
    sql="""SELECT p.id,p.status,p.created_at,u.member_code,u.display_name FROM menfess_posts p LEFT JOIN users u ON u.telegram_id=p.telegram_id """
    if token.isascii() and token.isdigit() and len(token)<=16:
        where="WHERE p.id=$1";args=(int(token),)
    else:
        ref=post_reference(raw)
        if not ref:
            await update.message.reply_text("Format: /menfessaudit <link postingan Telegram>");return
        chat_id,mid=ref
        if isinstance(chat_id,str):
            try:
                chat=await context.bot.get_chat(chat_id)
                if chat.type!="channel":raise ValueError("not channel")
                chat_id=chat.id
            except Exception:
                await update.message.reply_text("Channel pada link belum bisa diperiksa.");return
        where="WHERE p.channel_id=$1 AND (p.message_id=$2 OR p.audio_message_id=$2)";args=(chat_id,mid)
    async with db.POOL.acquire() as conn:row=await conn.fetchrow(sql+where,*args)
    if row:
        await update.message.reply_text(f"<b>Audit Unsent</b>\n{html.escape(row['member_code'] or 'Tidak terdaftar')} · {html.escape(row['display_name'] or 'Tidak tersedia')}\nStatus: {html.escape(row['status'])}",parse_mode="HTML")
    else:await update.message.reply_text("Postingan tidak ditemukan dalam catatan Unsent.")
