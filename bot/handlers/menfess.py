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
from bot.utils.panel_flow import keyboard, valid_panel
from bot.utils.permissions import get_member_record
from bot.utils.ui_helper import smart_render, edit_tracked_panel

log=logging.getLogger(__name__)
CATEGORIES={"someone":"To Someone","thanks":"Appreciation","night":"Late Night","random":"Random"}
KEY="unsent_draft"
LIMIT=10*1024*1024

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

def blocked_menu(links):
    return K([*links,[B("Cek ulang",callback_data="mf:home")],[B("Kembali",callback_data="mem:home")]])

def home_panel(ch,links=()):
    rows=[[B("Tulis menfess",callback_data="mf:new")],[B("Kirimanku",callback_data="mf:history")]]
    rows.extend(links)
    rows.append([B("Kembali",callback_data="mem:home")])
    return ("<b>RUTHLESS / UNSENT</b>\nAda yang belum sempat lu bilang?\n"
            "✅ Grup utama · Channel utama · Unsent terverifikasi.\n\n"
            "Tulis pesan, lampirkan foto atau lagu. Nama akun tidak ditampilkan oleh bot; "
            "operator/pemilik grup dapat melacak kode kiriman jika ada laporan. Jangan masukkan data pribadi.",K(rows))

def draft(context):
    d=context.user_data.get(KEY)
    if not d or d.get("expires",0)<monotonic():
        context.user_data.pop(KEY,None);return None
    return d

def fresh(context):
    context.user_data.pop("mem_awaiting",None);context.user_data.pop("admin_awaiting",None)
    d={"key":secrets.token_hex(12),"expires":monotonic()+900,"category":"random","body":"","photo":None,"audio":None,"song":None}
    context.user_data[KEY]=d
    return d

def categories():
    return keyboard([[("To Someone","mf:cat:someone"),("Appreciation","mf:cat:thanks")],
                     [("Late Night","mf:cat:night"),("Random","mf:cat:random")]],"mf:home")

def summary(d):
    return (f"<b>{CATEGORIES[d['category']]}</b>\n"+(html.escape(d["body"]) if d["body"] else "<i>Belum ada pesan.</i>")+
        "\n\nFoto: "+("terlampir" if d["photo"] else "opsional")+
        "\nLagu: "+("tautan" if d["song"] else "audio terlampir" if d["audio"] else "opsional")+
        "\nAnonim · langsung terbit setelah konfirmasi.")

def draft_keyboard(d):
    return keyboard([[("Ubah teks" if d["body"] else "Tulis teks","mf:edit:body"),("Kategori","mf:category")],
        [("Foto" if not d["photo"] else "Ganti foto","mf:edit:photo"),("Lagu","mf:edit:song")],
        [("Hapus foto","mf:clear:photo"),("Hapus lagu","mf:clear:song")],
        [("Preview & kirim","mf:preview")]],"mf:home")

async def cmd(update,context):
    if not update.message or not update.effective_user:return
    if update.effective_chat.type!="private":
        me=await context.bot.get_me()
        await update.message.reply_text("Menfess hanya di chat pribadi.",reply_markup=K([[B("Buka bot",url=f"https://t.me/{me.username}")]]))
        return
    context.user_data.pop(KEY,None)
    context.user_data.pop("mem_awaiting",None);context.user_data.pop("admin_awaiting",None)
    ch,err,links=await gate(context.bot,update.effective_user.id)
    text,kb=(err,blocked_menu(links)) if err else home_panel(ch,links)
    sent=await update.message.reply_text(text,parse_mode="HTML",reply_markup=kb)
    context.user_data.update(ui_panel_msg_id=sent.message_id,ui_panel_chat_id=sent.chat_id)

async def handle_input(update,context):
    d=draft(context);msg=update.message
    if not d or not d.get("input") or not msg or update.effective_chat.type!="private":return False
    if context.user_data.get("ui_panel_chat_id")!=msg.chat_id or d.get("panel")!=context.user_data.get("ui_panel_msg_id"):
        d.pop("input",None);return False
    kind=d["input"];text=(msg.text or "").strip()
    rec=await get_member_record(update.effective_user.id)
    if not rec or rec["status"]!="Active":
        context.user_data.pop(KEY,None);await msg.reply_text("Akses member tidak aktif.");return True
    error=None
    if kind=="body":
        if not text or len(text.encode("utf-16-le"))//2>600:error="Tulis pesan 1–600 karakter."
        else:d["body"]=text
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
    d.pop("input",None);d.pop("previewed",None);d["expires"]=monotonic()+900
    await edit_tracked_panel(context,msg,summary(d),draft_keyboard(d))
    return True

def post_text(d,pid):
    tag="#"+CATEGORIES[d["category"]].upper().replace(" ","_")
    return f"<b>{tag} / MF-{pid:04d}</b>\n\n{html.escape(d['body'])}\n\n<i>Sent anonymously.</i>"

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

async def publish(bot,uid,d,ch):
    if not d["body"].strip() or len(d["body"].encode("utf-16-le"))//2>600:return "Isi teks menfess 1–600 karakter dahulu."
    async with db.POOL.acquire() as conn:
        words=await conn.fetch("SELECT word FROM forbidden_words")
    body=d["body"].casefold()
    if any(r["word"] and r["word"].casefold() in body for r in words):
        return "Ada kata yang masuk filter Ruthless. Ubah pesan sebelum kirim."
    try:audio=await prepare_audio(bot,d["audio"])
    except Exception:return "Audio tidak bisa diproses. Ganti dengan tautan Spotify/YouTube."
    # Recheck membership at publication after preparing media.
    ch,err,_=await gate(bot,uid)
    if err:
        if audio:audio.close()
        return err
    pid,err=await reserve(uid,d,ch)
    if err:
        if audio:audio.close()
        return err
    post=None;audio_id=None;state="uncertain"
    try:
        me=await bot.get_me()
        buttons=[]
        if d["song"]:buttons.append([B("Dengarkan",url=d["song"])])
        if getattr(me,"username",None):buttons.append([B("Kirim menfess",url=f"https://t.me/{me.username}?start=hub")])
        kb=K(buttons) if buttons else None
        caption=post_text(d,pid)
        if d["photo"]:
            post=await bot.send_photo(ch.id,d["photo"],caption=caption,parse_mode="HTML",reply_markup=kb)
        elif audio:
            post=await bot.send_audio(ch.id,audio,caption=caption,title=f"Soundtrack MF-{pid:04d}",performer="Ruthless / Unsent",parse_mode="HTML",reply_markup=kb)
        else:
            post=await bot.send_message(ch.id,caption,parse_mode="HTML",reply_markup=kb,disable_web_page_preview=True)
        # Save primary message before attempting secondary audio; never retry the primary post.
        async with db.POOL.acquire() as conn:
            await conn.execute("UPDATE menfess_posts SET message_id=$2,status=$3 WHERE id=$1",pid,post.message_id,"partial" if audio and d["photo"] else "sent")
        if audio and d["photo"]:
            track=await bot.send_audio(ch.id,audio,title=f"Soundtrack MF-{pid:04d}",performer="Ruthless / Unsent",caption=f"Soundtrack · MF-{pid:04d}",reply_to_message_id=post.message_id)
            audio_id=track.message_id
        state="sent"
    except (BadRequest,Forbidden):
        state="partial" if post else "failed"
    except Exception:
        state="uncertain"
        log.warning("Unsent delivery uncertain for MF-%s",pid)
    finally:
        if audio:audio.close()
    async with db.POOL.acquire() as conn:
        await conn.execute("UPDATE menfess_posts SET status=$2,message_id=COALESCE($3,message_id),audio_message_id=$4,finished_at=NOW() WHERE id=$1",pid,state,getattr(post,"message_id",None),audio_id)
    return {"sent":f"<b>Menfess terbit</b>\nMF-{pid:04d} · {CATEGORIES[d['category']]}",
            "partial":f"MF-{pid:04d} terbit, tetapi soundtrack tambahan gagal. Jangan kirim ulang.",
            "failed":f"MF-{pid:04d} gagal diterbitkan. Cek akses bot dan data kiriman.",
            "uncertain":f"MF-{pid:04d} belum bisa dipastikan. Cek channel dan Kirimanku sebelum mengirim lagi."}[state]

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
    ch,err,links=await gate(context.bot,uid)
    if err:
        await smart_render(q,context,err,blocked_menu(links));return
    action=q.data;d=draft(context)
    if d:
        d.pop("input",None)
        if not action.startswith("mf:send:"):d.pop("previewed",None)
    if action=="mf:home":
        # Keep draft if user is only checking access; New explicitly resets.
        text,kb=home_panel(ch,links)
        if d:kb=K([[B("Lanjut draft",callback_data="mf:draft")],*kb.inline_keyboard])
    elif action=="mf:new":
        fresh(context);text="<b>Unsent</b>\nPilih kategori pesan.";kb=categories()
    elif action=="mf:history":
        async with db.POOL.acquire() as conn:
            rows=await conn.fetch("SELECT id,category,status,channel_id,message_id FROM menfess_posts WHERE telegram_id=$1 ORDER BY id DESC LIMIT 8",uid)
        states={"sent":"Terbit","failed":"Gagal","partial":"Sebagian terbit","uncertain":"Belum pasti","sending":"Belum pasti"}
        text="<b>Kirimanku</b>\n"+("\n".join(f"MF-{r['id']:04d} · {CATEGORIES.get(r['category'],'Unsent')} · {states.get(r['status'],'Belum pasti')}" for r in rows) or "Belum ada kiriman.")
        buttons=[]
        for r in rows:
            url=post_url(r["channel_id"],r["message_id"])
            if url:buttons.append([B(f"Buka MF-{r['id']:04d}",url=url)])
        kb=K([*buttons,[B("Kembali",callback_data="mf:home")]])
    elif not d:
        text="Draft habis atau bot baru dimulai ulang. Tulis menfess lagi.";kb=keyboard([[("Tulis menfess","mf:new")]],"mf:home")
    elif action.startswith("mf:cat:") and action.split(":")[-1] in CATEGORIES:
        d["category"]=action.split(":")[-1];text=summary(d);kb=draft_keyboard(d)
    elif action=="mf:category":
        text="Pilih kategori.";kb=categories()
    elif action.startswith("mf:edit:") and action.split(":")[-1] in ("body","photo","song"):
        kind=action.split(":")[-1];d["input"]=kind;d["panel"]=q.message.message_id
        text={"body":"Tulis pesan 1–600 karakter. Jangan masukkan data pribadi.",
              "photo":"Kirim satu foto. Pastikan tidak ada identitas yang tidak ingin dipublikasikan.",
              "song":"Kirim link Spotify/YouTube atau satu MP3/M4A maksimal 10 MB yang boleh dibagikan."}[kind]
        kb=keyboard([],"mf:draft")
    elif action in ("mf:clear:photo","mf:clear:song"):
        if action.endswith("photo"):d["photo"]=None
        else:d["song"]=None;d["audio"]=None
        text=summary(d);kb=draft_keyboard(d)
    elif action=="mf:preview":
        if not d["body"]:text="Isi teks dahulu.";kb=draft_keyboard(d)
        else:
            text="<b>Preview · terbit langsung</b>\n\n"+summary(d)
            kb=keyboard([[("Terbitkan sekarang",f"mf:send:{d['key']}"),("Edit lagi","mf:draft")]],"mf:home")
            # Render actual media in private preview; no channel interaction yet.
            if d["photo"] or d["audio"]:
                try:
                    if d["photo"]:sent=await context.bot.send_photo(q.message.chat_id,d["photo"],caption=text,parse_mode="HTML",reply_markup=kb)
                    else:sent=await context.bot.send_audio(q.message.chat_id,d["audio"],caption=text,parse_mode="HTML",reply_markup=kb)
                    context.user_data.update(ui_panel_msg_id=sent.message_id,ui_panel_chat_id=sent.chat_id)
                    d["previewed"]=True
                    try:await q.message.delete()
                    except Exception:pass
                    return
                except Exception:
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
            if text.startswith(("Ada kata","Audio tidak","Lengkapi akses","Keanggotaan","Batas","Bot belum","Konfigurasi","Member belum","Unsent belum","Grup utama","Channel utama","Channel Unsent","Database belum")):
                kb=keyboard([[("Edit lagi","mf:draft")]],"mf:home")
            else:
                context.user_data.pop(KEY,None);kb=keyboard([[("Kirimanku","mf:history"),("Tulis lagi","mf:new")]],"mf:home")
    else:
        text=summary(d);kb=draft_keyboard(d)
    msg=await smart_render(q,context,text,kb)
    if d and d.get("input") and msg:d["panel"]=msg.message_id

async def audit_cmd(update,context):
    """Identity lookup is limited to the same owner/operator policy as mute."""
    from bot.moderation_service import can_manage_mute
    if not update.message or update.effective_chat.type!="private":return
    if not await can_manage_mute(context.bot,update.effective_user.id):
        await update.message.reply_text("Audit Unsent hanya untuk operator/pemilik grup.");return
    token=(context.args[0] if context.args else "").upper().removeprefix("MF-")
    if not token.isascii() or not token.isdigit() or len(token)>16:
        await update.message.reply_text("Format: /menfessaudit MF-0024");return
    async with db.POOL.acquire() as conn:
        row=await conn.fetchrow("""SELECT p.id,p.status,p.created_at,u.member_code,u.display_name FROM menfess_posts p LEFT JOIN users u ON u.telegram_id=p.telegram_id WHERE p.id=$1""",int(token))
    if row:
        await update.message.reply_text(f"<b>Audit MF-{row['id']:04d}</b>\n{html.escape(row['member_code'] or 'Tidak terdaftar')} · {html.escape(row['display_name'] or 'Tidak tersedia')}\nStatus: {html.escape(row['status'])}",parse_mode="HTML")
    else:await update.message.reply_text("Kode menfess tidak ditemukan.")
