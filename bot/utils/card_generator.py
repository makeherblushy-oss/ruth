"""Landscape editorial member pass. No fake QR or public Telegram ID."""
import io
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageEnhance
from bot.config import settings

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"

def font(size, style="regular"):
    name={"regular":"Inter_400Regular.ttf","bold":"Inter_700Bold.ttf","serif":"NotoSerifDisplay-Regular.ttf"}[style]
    try:
        return ImageFont.truetype(str(FONTS/name),size)
    except OSError:
        return ImageFont.load_default(size=size)

def fit(draw,text,size,width,style="regular"):
    while size>15 and draw.textlength(text,font=font(size,style))>width:
        size-=1
    f=font(size,style)
    while len(text)>1 and draw.textlength(text,font=f)>width:
        text=text[:-2]+"…" if text.endswith("…") else text[:-1]+"…"
    return text,f

def textfit(draw,xy,value,size,width,color,style="regular"):
    value,f=fit(draw,str(value),size,width,style)
    draw.text(xy,value,font=f,fill=color)

def generate_member_card(member=None,avatar_bytes=None,**kwargs):
    data=dict(member or {});data.update(kwargs)
    code=str(data.get("member_code") or "—")
    name=" ".join(str(data.get("display_name") or "Member").split()) or "Member"
    role=str(data.get("role_name") or "Member")
    W,H=1080,620
    background=Image.new("RGB",(W,H));d=ImageDraw.Draw(background)
    for y in range(H):
        tone=(18+int(8*(1-y/H)),18+int(3*(1-y/H)),23+int(5*(1-y/H)))
        d.line((0,y,W,y),fill=tone)
    photo=None
    if avatar_bytes:
        try:
            with Image.open(io.BytesIO(avatar_bytes)) as img:
                if img.width*img.height<=30_000_000:
                    photo=ImageOps.fit(ImageOps.exif_transpose(img).convert("RGB"),(480,H),
                                       method=Image.Resampling.LANCZOS,centering=(.52,.40))
                    photo=ImageEnhance.Contrast(ImageOps.grayscale(photo).convert("RGB")).enhance(1.05)
        except (ValueError,OSError,Image.DecompressionBombError):
            photo=None
    if photo:
        mask=Image.new("L",(480,H));md=ImageDraw.Draw(mask)
        for x in range(480):
            a=int(255*min(1,x/175)**1.4);md.line((x,0,x,H),fill=a)
        background.paste(photo,(600,0),mask)
    else:
        d=ImageDraw.Draw(background)
        d.text((855,310),(name.strip()[:1] or "R").upper(),font=font(302,"serif"),
               fill="#44202d",anchor="mm")
    d=ImageDraw.Draw(background)
    brand=settings.circle_name.upper()
    textfit(d,(58,45)," ".join(brand),29,540,"#e5dfdc","bold")
    d.text((60,92),"M E M B E R  P A S S",font=font(17),fill="#ad8992")
    # Break lengthy IC names at a word boundary rather than shrink to tiny type.
    if d.textlength(name,font=font(58,"serif"))>545 and " " in name:
        words=name.split()
        splits=[(" ".join(words[:i])," ".join(words[i:])) for i in range(1,len(words))]
        first,second=min(splits,key=lambda pair:max(d.textlength(part,font=font(58,"serif")) for part in pair))
        textfit(d,(58,192),first,58,545,"#f4efea","serif")
        textfit(d,(58,264),second,58,545,"#f4efea","serif")
    else:
        textfit(d,(58,224),name,94,545,"#f4efea","serif")
    textfit(d,(62,344),role,29,535,"#c99b9f")
    d.text((62,478),"M E M B E R  I D",font=font(14),fill="#ae9c9f")
    textfit(d,(61,509),code,36,530,"#f6ede7","bold")
    status=str(data.get("membership_status") or data.get("status") or "").lower()
    label="PRIVATE CIRCLE" if status in ("active","") else "STATUS · "+status.upper()
    textfit(d,(62,578),label,15,535,"#a59b9d")
    out=io.BytesIO();background.save(out,format="PNG");out.seek(0);out.name=f"{code.lower()}_member.png"
    return out
