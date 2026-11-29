import io
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont, ImageOps
from bot.config import settings


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _load_mono_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _truncate_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    clean = " ".join(text.split())
    if draw.textlength(clean, font=font) <= max_width:
        return clean
    while len(clean) > 1 and draw.textlength(clean + "…", font=font) > max_width:
        clean = clean[:-1]
    return clean + "…"


def _create_matte_card_surface(width: int, height: int) -> Image.Image:
    """Membuat permukaan matte obsidian bersih dengan pantulan cahaya metalik halus."""
    base = Image.new("RGBA", (width, height), (10, 10, 13, 255))
    sheen = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(sheen)

    # Soft metallic light sheen di kanan atas
    cx, cy = width - 160, 80
    for r in range(460, 0, -12):
        alpha = int(20 * (1 - r / 460) ** 2)
        sdraw.ellipse([(cx - r, cy - r), (cx + r, cy + r)], fill=(255, 255, 255, alpha))

    return Image.alpha_composite(base, sheen)


def _draw_minimal_emblem(draw: ImageDraw.ImageDraw, x: int, y: int, size: int) -> None:
    """Monogram R geometris tipis dan bersih tanpa ornamen berlebihan."""
    draw.rounded_rectangle(
        [(x, y), (x + size, y + size)],
        radius=12,
        fill=(18, 18, 23, 255),
        outline=(52, 52, 62, 255),
        width=2,
    )
    pad = int(size * 0.28)
    x1, y1 = x + pad, y + pad
    x2, y2 = x + size - pad, y + size - pad
    mid_y = (y1 + y2) // 2

    draw.line([(x1, y1), (x1, y2)], fill=(244, 244, 245, 255), width=3)
    draw.line([(x1, y1), (x2, y1)], fill=(244, 244, 245, 255), width=3)
    draw.line([(x2, y1), (x2, mid_y)], fill=(244, 244, 245, 255), width=3)
    draw.line([(x1, mid_y), (x2, mid_y)], fill=(244, 244, 245, 255), width=3)
    draw.line([(x1 + 4, mid_y), (x2, y2)], fill=(220, 38, 38, 255), width=3)


def _paste_clean_avatar(
    canvas: Image.Image,
    avatar_bytes: bytes | None,
    initials: str,
    x: int,
    y: int,
    size: int,
) -> None:
    """Avatar bulat resolusi tinggi dengan hairline ring perak."""
    draw = ImageDraw.Draw(canvas)
    draw.ellipse(
        [(x - 3, y - 3), (x + size + 3, y + size + 3)],
        outline=(72, 72, 84, 255),
        width=2,
    )

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([(0, 0), (size - 1, size - 1)], fill=255)

    avatar_img: Image.Image | None = None
    if avatar_bytes:
        try:
            opened = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
            avatar_img = ImageOps.fit(opened, (size, size), method=Image.Resampling.LANCZOS)
        except Exception:
            avatar_img = None

    if avatar_img is None:
        avatar_img = Image.new("RGBA", (size, size), (22, 22, 28, 255))
        adraw = ImageDraw.Draw(avatar_img)
        f_init = _load_font(int(size * 0.34), bold=True)
        tw = adraw.textlength(initials, font=f_init)
        adraw.text(
            ((size - tw) / 2, size * 0.30),
            initials,
            fill=(212, 212, 216, 255),
            font=f_init,
        )

    canvas.paste(avatar_img, (x, y), mask)


def generate_member_card(
    member: dict,
    avatar_bytes: bytes | None = None,
    character_name: str | None = None,
) -> io.BytesIO:
    """
    Ultra-Clean Matte Black VIP Member Card (1050x630 px):
    Proporsi kartu metal modern, tipografi lega, tanpa grid atau kotak ramai.
    """
    width, height = 1050, 630
    canvas = _create_matte_card_surface(width, height)
    draw = ImageDraw.Draw(canvas)

    # Outer card silhouette (1px razor-thin metallic edge)
    draw.rounded_rectangle(
        [(18, 18), (width - 18, height - 18)],
        radius=30,
        fill=(13, 13, 17, 240),
        outline=(42, 42, 50, 255),
        width=2,
    )

    # Typography hierarchy
    f_brand = _load_font(24, bold=True)
    f_brand_sub = _load_mono_font(12, bold=False)
    f_code = _load_mono_font(22, bold=True)
    f_name = _load_font(38, bold=True)
    f_handle = _load_mono_font(16, bold=False)
    f_bio = _load_font(17, bold=False)
    f_meta_lbl = _load_mono_font(12, bold=True)
    f_meta_val = _load_font(20, bold=True)

    # 1. Top Header Bar (Clean & Open)
    _draw_minimal_emblem(draw, x=56, y=52, size=52)
    draw.text((124, 53), settings.circle_name.upper(), fill=(244, 244, 245, 255), font=f_brand)
    draw.text((124, 83), "PRIVATE CIRCLE MEMBER", fill=(113, 113, 122, 255), font=f_brand_sub)

    member_code = str(member.get("member_code", f"{settings.member_id_prefix}-0000"))
    code_w = draw.textlength(member_code, font=f_code)
    draw.text((width - 58 - code_w, 64), member_code, fill=(161, 161, 170, 255), font=f_code)

    # 2. Center Identity Section
    raw_name = str(member.get("display_name", "Member"))
    initials = "".join([p[0].upper() for p in raw_name.split()[:2]]) or "R"
    _paste_clean_avatar(canvas, avatar_bytes, initials, x=58, y=184, size=164)
    draw = ImageDraw.Draw(canvas)

    ix = 256
    max_w = width - ix - 58
    display_name = _truncate_text(draw, raw_name, f_name, max_width=max_w)
    raw_user = member.get("username")
    handle_parts = [f"@{raw_user}" if raw_user else "unlinked"]
    if character_name:
        handle_parts.append(f"RP: {character_name}")
    handle_str = _truncate_text(draw, "  •  ".join(handle_parts), f_handle, max_width=max_w)

    bio_raw = str(member.get("bio") or "").strip()
    bio_str = _truncate_text(
        draw,
        bio_raw if bio_raw else "One circle. One standard. No unnecessary noise.",
        f_bio,
        max_width=max_w,
    )

    draw.text((ix, 192), display_name, fill=(255, 255, 255, 255), font=f_name)
    draw.text((ix, 246), handle_str, fill=(142, 142, 154, 255), font=f_handle)
    draw.text((ix, 294), bio_str, fill=(180, 180, 192, 255), font=f_bio)

    # 3. Bottom Metadata Footer (Single thin divider, open layout)
    draw.line([(56, 446), (width - 56, 446)], fill=(32, 32, 39, 255), width=1)

    role_name = _truncate_text(draw, str(member.get("role_name", "Member")).upper(), f_meta_val, max_width=320)
    joined_at = member.get("joined_at")
    join_str = joined_at.strftime("%d %b %Y").upper() if isinstance(joined_at, datetime) else str(joined_at or "-")
    status = str(member.get("status", "Active")).upper()

    status_colors = {
        "ACTIVE": (74, 222, 128, 255),
        "ON LEAVE": (250, 204, 21, 255),
        "INACTIVE": (161, 161, 170, 255),
        "RESTRICTED": (251, 146, 60, 255),
        "BANNED": (248, 113, 113, 255),
    }
    st_color = status_colors.get(status, (228, 228, 231, 255))

    # Kolom 1: ROLE
    draw.text((58, 482), "CLEARANCE", fill=(100, 100, 112, 255), font=f_meta_lbl)
    draw.text((58, 508), role_name, fill=(244, 244, 245, 255), font=f_meta_val)

    # Kolom 2: JOINED
    draw.text((430, 482), "MEMBER SINCE", fill=(100, 100, 112, 255), font=f_meta_lbl)
    draw.text((430, 508), join_str, fill=(244, 244, 245, 255), font=f_meta_val)

    # Kolom 3: STATUS (Rata kanan)
    st_text = f"● {status}"
    st_w = draw.textlength(st_text, font=f_meta_val)
    lbl_w = draw.textlength("STATUS", font=f_meta_lbl)
    draw.text((width - 58 - lbl_w, 482), "STATUS", fill=(100, 100, 112, 255), font=f_meta_lbl)
    draw.text((width - 58 - st_w, 508), st_text, fill=st_color, font=f_meta_val)

    final_rgb = canvas.convert("RGB")
    buf = io.BytesIO()
    buf.name = f"{member_code}.png"
    final_rgb.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf
