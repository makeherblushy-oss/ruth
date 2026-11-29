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


def generate_member_card(
    member: dict | None = None,
    avatar_bytes: bytes | None = None,
    **kwargs,
) -> io.BytesIO:
    """Menghasilkan VIP Membership Card resolusi tinggi 1200x680 dengan PP & tipografi tegas."""
    data = dict(member) if member else {}
    data.update(kwargs)

    member_code = str(data.get("member_code") or f"{settings.member_id_prefix}-0001")
    display_name = str(data.get("display_name") or "Member")[:24]
    username = str(data.get("username") or "").lstrip("@")
    handle_str = f"@{username}" if username else f"ID: {data.get('telegram_id') or '-'}"
    role_name = str(data.get("role_name") or "Member").upper()
    status_str = str(data.get("membership_status") or data.get("status") or "ACTIVE").upper()
    bio_raw = str(data.get("bio") or "-").strip()
    bio_str = (bio_raw[:54] + "...") if len(bio_raw) > 54 else bio_raw
    char_name = str(data.get("char_name") or data.get("character_name") or "-")
    msg_count = int(data.get("message_count") or 0)

    joined_raw = data.get("joined_at")
    if isinstance(joined_raw, datetime):
        joined_str = joined_raw.strftime("%d %b %Y").upper()
    elif joined_raw:
        joined_str = str(joined_raw)[:10]
    else:
        joined_str = datetime.now().strftime("%d %b %Y").upper()

    W, H = 1200, 680
    card = Image.new("RGBA", (W, H), (16, 18, 24, 255))
    draw = ImageDraw.Draw(card)

    # Gradasi latar belakang dark slate metalik agar tidak flat/suram
    for y in range(H):
        ratio = y / H
        r = int(20 + ratio * 12)
        g = int(22 + ratio * 14)
        b = int(30 + ratio * 18)
        draw.line([(0, y), (W, y)], fill=(r, g, b, 255))

    # Tekstur garis diagonal halus
    for offset in range(-H, W, 28):
        draw.line([(offset, 0), (offset + H, H)], fill=(255, 255, 255, 9), width=1)

    # Glow merah crimson di bagian kiri atas
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow)
    for radius in range(360, 0, -12):
        alpha = int(32 * (1 - radius / 360))
        g_draw.ellipse([180 - radius, 120 - radius, 180 + radius, 120 + radius], fill=(220, 38, 56, alpha))
    card = Image.alpha_composite(card, glow)
    draw = ImageDraw.Draw(card)

    # Panel dalam dengan border metalik & aksen merah
    pad = 24
    draw.rounded_rectangle(
        [pad, pad, W - pad, H - pad],
        radius=28,
        fill=(24, 27, 36, 235),
        outline=(68, 74, 92, 255),
        width=2,
    )

    # Strip aksen merah di sisi kiri kartu
    draw.rounded_rectangle([pad, pad + 40, pad + 8, H - pad - 40], radius=4, fill=(225, 45, 62, 255))

    # Font hierarki besar & tegas
    f_brand = _load_font(FONT_BOLD_CANDIDATES, 34)
    f_sub = _load_font(FONT_BOLD_CANDIDATES, 16)
    f_code = _load_font(FONT_BOLD_CANDIDATES, 28)
    f_name = _load_font(FONT_BOLD_CANDIDATES, 46)
    f_handle = _load_font(FONT_REG_CANDIDATES, 24)
    f_role = _load_font(FONT_BOLD_CANDIDATES, 20)
    f_bio = _load_font(FONT_REG_CANDIDATES, 21)
    f_lbl = _load_font(FONT_BOLD_CANDIDATES, 15)
    f_val = _load_font(FONT_BOLD_CANDIDATES, 23)

    # HEADER KARTU
    logo_x, logo_y = 64, 56
    draw.rounded_rectangle(
        [logo_x, logo_y, logo_x + 64, logo_y + 64],
        radius=14,
        fill=(225, 45, 62, 255),
    )
    logo_letter = settings.circle_name[:1].upper()
    l_bbox = draw.textbbox((0, 0), logo_letter, font=f_brand)
    draw.text(
        (logo_x + (64 - (l_bbox[2] - l_bbox[0])) // 2, logo_y + 11),
        logo_letter,
        fill=(255, 255, 255, 255),
        font=f_brand,
    )

    draw.text((146, 56), settings.circle_name.upper(), fill=(248, 250, 252, 255), font=f_brand)
    draw.text((146, 98), "OFFICIAL VIP ACCESS PASS", fill=(165, 174, 194, 255), font=f_sub)

    # Badge Member Code di kanan atas
    code_bbox = draw.textbbox((0, 0), member_code, font=f_code)
    cw = code_bbox[2] - code_bbox[0]
    badge_w = cw + 44
    badge_x = W - 64 - badge_w
    draw.rounded_rectangle(
        [badge_x, 58, W - 64, 114],
        radius=12,
        fill=(36, 40, 54, 255),
        outline=(225, 45, 62, 220),
        width=2,
    )
    draw.text((badge_x + 22, 70), member_code, fill=(255, 255, 255, 255), font=f_code)

    # Garis pemisah header
    draw.line([(64, 146), (W - 64, 146)], fill=(52, 58, 74, 255), width=2)

    # FOTO PROFIL (AVATAR BOX BESAR)
    av_size = 250
    av_x, av_y = 68, 178
    draw.rounded_rectangle(
        [av_x - 6, av_y - 6, av_x + av_size + 6, av_y + av_size + 6],
        radius=26,
        fill=(34, 38, 50, 255),
        outline=(225, 45, 62, 255),
        width=3,
    )

    avatar_img = _prepare_avatar(avatar_bytes, display_name, av_size).convert("RGBA")
    mask = Image.new("L", (av_size, av_size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, av_size, av_size], radius=20, fill=255)
    card.paste(avatar_img, (av_x, av_y), mask)

    # IDENTITAS UTAMA DI SEBELAH FOTO PROFIL
    info_x = 356
    draw.text((info_x, 178), display_name, fill=(255, 255, 255, 255), font=f_name)
    draw.text((info_x, 236), handle_str, fill=(175, 185, 206, 255), font=f_handle)

    # Pill Jabatan (Clearance Badge)
    role_bbox = draw.textbbox((0, 0), role_name, font=f_role)
    rw = role_bbox[2] - role_bbox[0]
    draw.rounded_rectangle(
        [info_x, 282, info_x + rw + 36, 326],
        radius=10,
        fill=(225, 45, 62, 45),
        outline=(225, 45, 62, 255),
        width=2,
    )
    draw.text((info_x + 18, 292), role_name, fill=(255, 120, 132, 255), font=f_role)

    # Karakter RP & Bio
    char_label = f"CHARACTER: {char_name.upper()}" if char_name and char_name != "-" else "CHARACTER: UNASSIGNED"
    draw.text((info_x, 348), char_label, fill=(215, 222, 236, 255), font=f_sub)
    draw.text((info_x, 382), f"“{bio_str}”" if bio_str != "-" else "No bio set.", fill=(158, 168, 188, 255), font=f_bio)

    # Garis pemisah footer
    draw.line([(64, 468), (W - 64, 468)], fill=(52, 58, 74, 255), width=2)

    # FOOTER KOLOM DATA & QR VERIFIKASI
    foot_y_lbl = 496
    foot_y_val = 524

    # Kolom 1: Member Since
    draw.text((68, foot_y_lbl), "MEMBER SINCE", fill=(135, 145, 168, 255), font=f_lbl)
    draw.text((68, foot_y_val), joined_str, fill=(245, 247, 252, 255), font=f_val)

    # Kolom 2: Activity Score
    draw.text((356, foot_y_lbl), "ACTIVITY LOG", fill=(135, 145, 168, 255), font=f_lbl)
    draw.text((356, foot_y_val), f"{msg_count:,} MESSAGES", fill=(245, 247, 252, 255), font=f_val)

    # Kolom 3: Status
    draw.text((660, foot_y_lbl), "ACCOUNT STATUS", fill=(135, 145, 168, 255), font=f_lbl)
    status_color = (52, 211, 153, 255) if status_str == "ACTIVE" else (248, 113, 113, 255)
    draw.ellipse([660, foot_y_val + 6, 674, foot_y_val + 20], fill=status_color)
    draw.text((684, foot_y_val), status_str, fill=status_color, font=f_val)

    # QR Code Verifikasi di pojok kanan bawah
    _draw_fake_qr(draw, W - 68 - 118, 492, 118, f"{settings.circle_name}:{member_code}")

    out_buf = io.BytesIO()
    out_buf.name = f"{member_code.lower()}_vip_card.png"
    card.convert("RGB").save(out_buf, format="PNG", optimize=True)
    out_buf.seek(0)
    return out_buf
