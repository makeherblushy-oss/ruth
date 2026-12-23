import io
import os
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont, ImageOps
from bot.config import settings

FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
]

FONT_REG_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
]


def _load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _draw_fake_qr(draw: ImageDraw.ImageDraw, x: int, y: int, size: int, seed_text: str) -> None:
    """Menggambar matriks kode verifikasi di sudut kartu agar tampilan penuh dan autentik."""
    cells = 9
    cell_px = size // cells
    seed_val = sum(ord(c) * (idx + 1) for idx, c in enumerate(seed_text))

    for row in range(cells):
        for col in range(cells):
            is_finder = (
                (row < 3 and col < 3)
                or (row < 3 and col >= cells - 3)
                or (row >= cells - 3 and col < 3)
            )
            if is_finder:
                border = row in (0, 2, cells - 3, cells - 1) or col in (0, 2, cells - 3, cells - 1)
                center = (row == 1 and col == 1) or (row == 1 and col == cells - 2) or (row == cells - 2 and col == 1)
                filled = border or center
            else:
                filled = ((seed_val + row * 17 + col * 31) % 3) == 0

            if filled:
                x0 = x + col * cell_px
                y0 = y + row * cell_px
                draw.rectangle([x0, y0, x0 + cell_px - 2, y0 + cell_px - 2], fill=(220, 224, 232))


def _prepare_avatar(avatar_bytes: bytes | None, display_name: str, box_size: int) -> Image.Image:
    """Memotong foto profil Telegram ke ukuran bingkai atau membuat monogram jika tidak ada PP."""
    if avatar_bytes:
        try:
            raw_img = Image.open(io.BytesIO(avatar_bytes)).convert("RGB")
            fitted = ImageOps.fit(raw_img, (box_size, box_size), method=Image.Resampling.LANCZOS)
            return fitted
        except Exception:
            pass

    fallback = Image.new("RGB", (box_size, box_size), (32, 35, 44))
    f_draw = ImageDraw.Draw(fallback)
    for step in range(box_size):
        tone = 28 + int((step / box_size) * 24)
        f_draw.line([(0, step), (box_size, step)], fill=(tone, tone + 2, tone + 8))

    initial = (display_name.strip()[:1] or "R").upper()
    f_font = _load_font(FONT_BOLD_CANDIDATES, 110)
    bbox = f_draw.textbbox((0, 0), initial, font=f_font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    f_draw.text(
        ((box_size - tw) // 2, (box_size - th) // 2 - 10),
        initial,
        fill=(235, 64, 78),
        font=f_font,
    )
    return fallback


def generate_member_card(member=None,avatar_bytes=None,**kwargs):
    data=dict(member or {});data.update(kwargs)
    code=str(data.get("member_code") or "—")
    name=str(data.get("display_name") or "Member")
    role=str(data.get("role_name") or "Member")
    status=str(data.get("membership_status") or data.get("status") or "Active")
    W,H=1080,600
    card=Image.new("RGB",(W,H),(19,20,24));draw=ImageDraw.Draw(card)
    def fitted(value,size,maxw,bold=False):
        fonts=FONT_BOLD_CANDIDATES if bold else FONT_REG_CANDIDATES
        font=_load_font(fonts,size)
        while size>15 and draw.textbbox((0,0),value,font=font)[2]>maxw:
            size-=2;font=_load_font(fonts,size)
        return font
    brand=settings.circle_name.upper()
    draw.text((56,42),brand,font=fitted(brand,37,750,True),fill=(238,239,243))
    draw.text((56,92),"MEMBER PASS",font=fitted("MEMBER PASS",21,400),fill=(160,162,171))
    draw.text((W-56,55),code,font=fitted(code,27,350,True),fill=(226,87,97),anchor="ra")
    avatar=_prepare_avatar(avatar_bytes,name,250)
    card.paste(avatar,(56,170))
    x=348
    draw.text((x,167),name,font=fitted(name,53,670,True),fill=(248,248,250))
    handle="@"+data["username"] if data.get("username") else "Member"
    draw.text((x,240),handle,font=fitted(handle,27,670),fill=(167,172,181))
    draw.text((x,300),role,font=fitted(role,35,670,True),fill=(231,94,104))
    char=str(data.get("char_name") or "—")
    draw.text((x,361),"RP · "+char,font=fitted("RP · "+char,25,670),fill=(207,208,215))
    joined=data.get("joined_at")
    date=joined.strftime("%d %b %Y") if isinstance(joined,datetime) else str(joined or "—")[:10]
    draw.text((56,494),"MEMBER SINCE",font=fitted("MEMBER SINCE",19,350),fill=(143,145,152))
    draw.text((56,528),date,font=fitted(date,26,350,True),fill=(242,242,246))
    draw.text((W-56,494),"STATUS",font=fitted("STATUS",19,350),fill=(143,145,152),anchor="ra")
    draw.text((W-56,528),status,font=fitted(status,26,350,True),fill=(242,242,246),anchor="ra")
    out=io.BytesIO();card.save(out,format="PNG");out.seek(0);out.name=f"{code.lower()}_member.png";return out
