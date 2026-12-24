"""Self-contained, offline HTML of the member-submitted Christmas board."""
import base64
import io
from PIL import Image
import html
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

ASSETS=Path(__file__).resolve().parents[1]/"assets"/"christmas_board"
WIB=ZoneInfo("Asia/Jakarta")

@lru_cache(maxsize=12)
def asset(name,mime):
    return "data:"+mime+";base64,"+base64.b64encode((ASSETS/name).read_bytes()).decode("ascii")

def jpeg(raw):
    if not isinstance(raw,(bytes,bytearray,memoryview)) or not bytes(raw).startswith(b"\xff\xd8"):
        raise ValueError("Invalid board thumbnail")
    return "data:image/jpeg;base64,"+base64.b64encode(raw).decode("ascii")

def ratio_for(entry):
    """Keep the full original composition; presets choose the paper format."""
    choice=entry.get("shape","auto")
    presets={"square":1.0,"portrait":.75,"landscape":4/3}
    if choice in presets:return presets[choice]
    with Image.open(io.BytesIO(entry["photo"])) as im:
        return max(.50,min(2.0,im.width/max(1,im.height)))


def _card(entry,index):
    kind="Together" if entry.get("kind")=="together" else "My Christmas"
    name=html.escape(str(entry.get("display_name") or "Member")[:64])
    caption=html.escape(str(entry.get("caption") or "")[:120])
    picture=jpeg(entry["photo"])
    ratio=ratio_for(entry)
    return f'''<figure class="polaroid p{index%8}" style="--photo-ratio:{ratio:.4f}">
        <span class="clip" aria-hidden="true"></span>
        <button type="button" class="photo-open" aria-label="Lihat polaroid {name}"><img src="{picture}" alt="Polaroid {name}"></button>
        <figcaption><span class="kind">{kind}</span><h2>{name}</h2><p>{caption}</p><span class="paper-stamp" aria-label="Ruthless">RUTHLESS</span></figcaption>
    </figure>'''

def render_board(entries, *, preview=False, generated_at=None):
    """Reads only explicit participant photos/names/captions; no external calls."""
    now=generated_at or datetime.now(WIB)
    fmt=now.astimezone(WIB).strftime("%d %b %Y · %H:%M WIB")
    count=len(entries)
    demo=preview
    title="First Christmas."
    status="PREVIEW PRIBADI" if preview else "RUTHLESS"
    sub="Polaroid belum ditempel." if preview else "Our first December together."
    groups=[]
    for start in range(0,count,4):
        groups.append('<section class="rope-row">'+"".join(_card(entry,start+i) for i,entry in enumerate(entries[start:start+4]))+'</section>')
    cards="".join(groups)
    if not cards:
        cards='<div class="empty"><strong>Belum ada polaroid.</strong><br>Tempel foto pertama lewat bot Ruthless.</div>'
    template='''<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; font-src data:; style-src 'unsafe-inline' data:; script-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'">
<title>Ruthless · First Christmas</title>
<style>
@font-face{font-family:Hand;src:url('__FONT__') format('truetype');font-weight:700;font-display:swap}
:root{--room-image:url('__ROOM__');color-scheme:dark;--ivory:#e7e1d4;--paper:#eee9df;--muted:#b0ad9e;--ink:#252720}
*{box-sizing:border-box}
html{scroll-behavior:auto}
body{margin:0;background:#211c16;color:var(--ivory);font-family:Arial,system-ui,sans-serif;min-height:100vh}
body:before{content:"";position:fixed;inset:0;z-index:-2;background:linear-gradient(90deg,rgba(16,20,16,.10),rgba(12,18,15,.42) 37%,rgba(12,16,13,.60)),var(--room-image) center center/cover no-repeat}
body:after{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;background:radial-gradient(ellipse at 28% 62%,transparent 12%,rgba(0,0,0,.13) 70%,rgba(0,0,0,.35))}
.toolbar{position:relative;display:flex;justify-content:space-between;align-items:center;gap:8px;max-width:1700px;margin:auto;padding:22px 4vw;color:#fff;text-shadow:0 1px 8px #000}
.brand{font-weight:700;font-size:15px;letter-spacing:.24em}
.tools{display:flex;align-items:center;gap:8px}
.toolbar button,.exit{font:inherit;font-size:12px;color:#f2e9db;border:1px solid #ffffff45;background:#15201bd9;border-radius:7px;padding:10px 13px;cursor:pointer}
.toolbar button:hover,.exit:hover{background:#344438}
.scene{max-width:1660px;margin:0 auto; padding:8px 4vw 40px;display:grid;grid-template-columns:minmax(180px,26%) minmax(0,74%);align-items:start;gap:25px}
.intro{padding:35px 0 15px 0;align-self:start;text-shadow:0 2px 15px #110e09}
.intro-small{font-size:10px;letter-spacing:.22em;font-weight:bold;text-transform:uppercase;color:#e0d8ca}
.intro h1{font-family:Georgia,'Times New Roman',serif;font-size:clamp(38px,4.1vw,75px);font-weight:normal;line-height:.96;margin:15px 0 12px;color:var(--ivory);letter-spacing:-.04em}
.intro p{font-size:14px;line-height:1.65;max-width:225px;margin:14px 0 0}
.marker{font-family:Hand,cursive;font-size:26px;line-height:1.05;transform:rotate(-5deg);margin:18px 0}
.board{position:relative;isolation:isolate;background:#192c24;border:10px solid #3c2f2c;border-radius:5px;padding:40px 30px 34px;box-shadow:0 30px 45px #090a08a3,inset 0 0 0 1px #070f0bd9,inset 0 0 70px #07120a69;overflow:hidden}
.board:before{content:"";position:absolute;inset:0;z-index:-1;opacity:.30;pointer-events:none;background:radial-gradient(ellipse at 50% 25%,#ad93733b,transparent 64%),url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='170' height='170'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.8' numOctaves='3' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' opacity='.6' filter='url(%23n)'/%3E%3C/svg%3E")}
.ornament{position:absolute;width:150px;mask-image:radial-gradient(ellipse at 55% 48%,#000 45%,transparent 77%);pointer-events:none;z-index:1;filter:drop-shadow(0 6px 6px #0008)}
.ornament-left{top:-43px;left:-47px;transform:rotate(-42deg)}
.ornament-right{top:-45px;right:-50px;transform:rotate(38deg)}
.star{position:absolute;width:36px;top:21px;right:100px;rotate:12deg;filter:drop-shadow(1px 4px 5px #0006)}
.board-head{position:relative;z-index:2;text-align:center;margin:0 40px 25px;min-height:80px}
.kicker{font-size:10px;letter-spacing:.22em;opacity:.82;text-transform:uppercase}
.board-head h2{font-family:Georgia,serif;font-size:clamp(26px,3vw,43px);font-weight:normal;line-height:1.05;letter-spacing:-.025em;margin:7px 0}
.board-head .hand{font-family:Hand,cursive;color:#dccca6;font-size:clamp(19px,2vw,29px);margin:0;rotate:-2deg}
.chalk{position:absolute;width:51px;height:51px;top:-5px;left:-33px;opacity:.47;transform:rotate(-14deg);stroke:#c0b6a1;fill:none;stroke-width:1.7;stroke-linecap:round;pointer-events:none}
.grid{position:relative;display:flex;flex-direction:column;gap:39px;padding:13px 1px 18px}
.rope-row{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:17px;position:relative;align-items:start}
.pair{position:relative;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:17px;align-items:start}
.rope-row:before,.pair:before{content:"";position:absolute;left:-10px;right:-10px;top:-13px;height:20px;pointer-events:none;background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1200 20' preserveAspectRatio='none'%3E%3Cpath d='M0 5 Q600 15 1200 5' stroke='%233a3021' stroke-opacity='.65' stroke-width='3.4' fill='none'/%3E%3Cpath d='M0 4 Q600 14 1200 4' stroke='%23c0ae8a' stroke-width='2' fill='none'/%3E%3C/svg%3E") center/100% 100% no-repeat}
.pair:before{display:none}
.polaroid{position:relative;margin:0;background:linear-gradient(135deg,#f3eee6,#e5dfd3);color:var(--ink);box-shadow:1px 9px 12px #06130cc9,0 0 0 1px #b1ab9f22;padding:8px 8px 12px;transform:rotate(var(--tilt)) translateY(var(--shift));min-width:0;text-align:left;isolation:isolate}

.p0{--tilt:-2.4deg;--shift:3px}.p1{--tilt:1.6deg;--shift:0px}.p2{--tilt:-1.3deg;--shift:7px}.p3{--tilt:2.6deg;--shift:2px}.p4{--tilt:2.2deg;--shift:0px}.p5{--tilt:-1.7deg;--shift:7px}.p6{--tilt:1.2deg;--shift:2px}.p7{--tilt:-2deg;--shift:5px}
.clip{position:absolute;z-index:2;top:-15px;left:45%;width:18px;height:32px;border-radius:2px;background:linear-gradient(90deg,#675643,#ae9470 22%,#967955 55%,#b6a082 78%,#6a5540);box-shadow:1px 3px 4px #34271a8c;transform:rotate(-6deg)}
.clip:before{content:"";position:absolute;top:13px;left:0;right:0;height:4px;background:#554f46;box-shadow:0 1px 2px #34291b77}
.photo-open{display:block;cursor:zoom-in;padding:0;border:0;background:#d9d3c7;width:100%;overflow:hidden;aspect-ratio:1/1.08;text-align:left}
.photo-open img{display:block;width:100%;height:100%;object-fit:contain;/* preserve the uploaded frame */object-position:center;}
figcaption{padding:9px 2px 0;min-height:112px;overflow-wrap:anywhere}
.kind{font:700 9px Arial,sans-serif;letter-spacing:.08em;text-transform:uppercase;color:#627062}
figcaption h2{font-size:clamp(13px,1.25vw,18px);font-weight:700;line-height:1.2;letter-spacing:-.025em;margin:4px 0 6px}
figcaption p{font-family:Georgia,serif;font-style:italic;font-weight:normal;font-size:clamp(13px,1.25vw,17px);line-height:1.24;white-space:pre-wrap;color:#35392e;margin:0}
.board-foot{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:21px;padding:10px 2px 0;color:#d2c6af;font-size:10px;letter-spacing:.09em}
.board-foot .hand{font-family:Hand,cursive;letter-spacing:0;font-size:25px;rotate:-4deg}
.empty{grid-column:1/-1;text-align:center;color:#e3d8c1;line-height:1.7;border:1px dashed #c9b68b45;padding:44px 15px}
dialog{max-width:min(92vw,680px);width:100%;padding:12px;background:#ede7dc;color:#202520;border:0;border-radius:3px;box-shadow:0 12px 50px #0008}
dialog::backdrop{background:#0b100de8}
dialog img{width:100%;max-height:65vh;object-fit:contain;display:block;background:#161b17}
dialog h3{font-size:20px;margin:14px 6px 3px}dialog p{font-family:Hand,cursive;font-size:25px;margin:5px 6px;white-space:pre-wrap;overflow-wrap:anywhere}
dialog button{float:right;margin:6px;padding:8px 12px;border:0;background:#243b2b;color:white;border-radius:4px;font-size:13px}
.exit{display:none;position:fixed;z-index:9;bottom:15px;right:15px}
body.present .toolbar,body.present .intro{display:none}
body.present .scene{display:block;padding:20px 4vw 40px;max-width:1400px}
body.present .board{max-width:1060px;margin:auto}
body.present .exit{display:block;opacity:.45}
body.present .exit:hover{opacity:1}
.preview-only .rope-row,.preview-only .pair{grid-template-columns:1fr}.preview-only .grid{max-width:280px;margin:0 auto}
.preview-only .board{max-width:520px}
@media(max-width:1050px){.scene{grid-template-columns:23% 1fr;gap:15px;padding-inline:3vw}.rope-row{display:flex;flex-direction:column;gap:35px}.rope-row:before{display:none}.pair{width:100%;gap:15px}.pair:before{display:block}.board{padding:36px 20px 24px}}
@media(max-width:740px){.toolbar{padding:15px 15px}.brand{font-size:12px}.toolbar button{font-size:11px;padding:8px 10px}.scene{display:block;padding:0 10px 25px}.intro{padding:20px 16px 32px;min-height:200px}.intro h1{font-size:43px}.intro p{max-width:220px;font-size:13px}.marker{font-size:22px}.board{border-width:6px;padding:28px 15px 18px}.board-head{margin:0 23px 24px}.ornament{width:115px}.ornament-left{left:-31px;top:-31px}.ornament-right{right:-31px;top:-30px}.star{width:28px;right:59px;top:17px}.chalk{width:32px;height:32px;left:-21px;top:2px}.grid{gap:35px}.rope-row{gap:35px}.pair{gap:12px}.polaroid{padding:6px 6px 9px}figcaption{min-height:105px}.board-foot{flex-wrap:wrap;font-size:9px}.board-foot .hand{font-size:20px}body:before{background-position:33% center}body.present .scene{padding:10px 6px 30px}}
@media(max-width:330px){.pair{grid-template-columns:1fr;gap:34px}.grid{padding-inline:18px}.polaroid{transform:rotate(var(--tilt))}.board-head{margin:0 8px 25px}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important}}
@media print{body:before,body:after,.toolbar,.intro,.exit{display:none}.scene{display:block;padding:0}.board{-webkit-print-color-adjust:exact;print-color-adjust:exact;box-shadow:none;break-inside:auto;border-width:5px}.polaroid{break-inside:avoid}.rope-row{grid-template-columns:repeat(2,minmax(0,1fr))}}

/* The room is the background, and the physical board is the interface. */
.toolbar{padding:12px 4vw 11px}
.scene{grid-template-columns:minmax(150px,24%) minmax(0,76%);gap:20px;padding-top:1vh}
.room-space{min-height:1px}
.board{padding-top:27px}
.board-head{display:flex;justify-content:space-between;align-items:center;text-align:left;margin:4px 30px 32px;gap:12px;min-height:75px}
.paper-label{background:#e0d6c6;color:#222720;box-shadow:2px 5px 8px #10150db0;transform:rotate(-1.2deg);position:relative;padding:12px 22px 11px;min-width:0}
.paper-label:before,.paper-label:after{content:"";position:absolute;top:-5px;width:31px;height:13px;background:#b4a080b8;box-shadow:0 1px 1px #312a1850;transform:rotate(-20deg)}
.paper-label:before{left:-8px}.paper-label:after{right:-9px;transform:rotate(17deg)}
.paper-label .kicker{font-size:9px;font-weight:bold;letter-spacing:.14em}
.paper-label h2{font-family:Georgia,serif;font-size:clamp(24px,3.25vw,42px);margin:5px 0 3px;line-height:1.07;letter-spacing:-.04em}
.small-date{font-size:9px;letter-spacing:.14em;color:#687363}
.chalk-script{font-family:Hand,cursive;font-size:clamp(21px,3vw,35px);color:#b7ad99;transform:rotate(-6deg);line-height:1.05;margin:0 4px;max-width:165px;opacity:.83}
.chalk{display:none}
.ornament{opacity:.88}
.board-foot{font-size:9px;letter-spacing:.06em}
body.present .room-space{display:none}
@media(max-width:740px){
  body:before{background-position:0% center}
  .toolbar{padding:9px 13px}.toolbar .brand{font-size:11px;letter-spacing:.13em}
  .scene{display:block;padding:8px 8px 24px}
  .room-space{height:7px}
  .board{border-width:7px;padding:22px 13px 16px}
  .board-head{margin:2px 10px 33px;min-height:66px;gap:7px}
  .paper-label{padding:9px 13px 8px}.paper-label .kicker{font-size:8px;letter-spacing:.08em}
  .paper-label h2{font-size:clamp(22px,6.5vw,35px)}.small-date{font-size:8px}
  .chalk-script{font-size:clamp(19px,5.5vw,29px);max-width:104px}
  .grid{gap:34px}.pair{gap:14px}.board-foot{gap:6px;font-size:8px}
}
@media(max-width:330px){.pair{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.grid{padding-inline:0}.paper-label{padding-inline:9px}.chalk-script{font-size:17px;max-width:75px}}

/* Night lounge: original editorial composition, continuous rope and varied photo paper. */
body:before{background:linear-gradient(100deg,rgba(6,12,10,.15),rgba(7,11,10,.42) 50%,rgba(3,8,6,.60)),var(--room-image) center center/cover no-repeat}
.snow{position:fixed;inset:0;overflow:hidden;pointer-events:none;z-index:-1;opacity:.38}
.snow:before,.snow:after{content:"";position:absolute;inset:-120px 0 0;background-repeat:repeat;background-size:173px 181px;background-image:radial-gradient(1px 1px at 19px 13px,#f3ebde 85%,transparent),radial-gradient(1.4px 1.4px at 129px 79px,#e9dcca 80%,transparent),radial-gradient(.8px .8px at 64px 144px,#fff 75%,transparent);animation:snowfall 22s linear infinite}
.snow:after{background-size:257px 223px;opacity:.42;animation-duration:34s;animation-delay:-12s;transform:translateY(-80px)}
@keyframes snowfall{from{transform:translate3d(0,-100px,0)}to{transform:translate3d(14px,121px,0)}}
@media(prefers-reduced-motion:reduce){.snow:before,.snow:after{animation:none}}
.scene{grid-template-columns:minmax(140px,24%) minmax(0,76%);padding-top:18px}
.intro{align-self:start;padding:25px 0 0}
.intro h1{margin-top:17px;font-size:clamp(40px,4.7vw,78px)}
.intro .marker{font-size:23px;opacity:.8}
.board{padding:37px 28px 25px;background:#192b23}
.board-head{display:block;text-align:center;margin:0 35px 28px}
.board-head .hand{font-size:23px;opacity:.84}
.board-head h2{font-size:clamp(28px,3.3vw,43px)}
.ornament{opacity:.90;width:155px}
.grid{gap:40px;--columns:4}
.rope-row{display:grid;grid-template-columns:repeat(var(--columns),minmax(0,1fr));gap:18px;position:relative;align-items:start}
.rope-row:before{display:block;top:-15px;left:-19px;right:-19px;height:22px}
.rope-row:after{content:"";position:absolute;pointer-events:none;top:-10px;left:-18px;right:-18px;height:5px;background:radial-gradient(circle at 3px 2px,#a98b61 2px,transparent 3px) left center/7px 5px no-repeat,radial-gradient(circle at 4px 2px,#a98b61 2px,transparent 3px) right center/7px 5px no-repeat}
.photo-open{aspect-ratio:var(--photo-ratio,1);background:#dcd5c8}
.photo-open img{object-fit:contain}
figcaption .kind{font-size:8px;letter-spacing:.10em}
figcaption h2{font-size:15px;margin:4px 0}
figcaption p{font-family:Georgia,serif;font-style:italic;font-size:15px;line-height:1.28}
.polaroid .clip{top:-17px}
.preview-only .rope-row{grid-template-columns:1fr}
@media(max-width:1100px){.grid{--columns:3}.rope-row{display:grid;grid-template-columns:repeat(var(--columns),minmax(0,1fr));gap:15px}.board{padding-inline:20px}}
@media(max-width:740px){.scene{display:block;padding:0 10px 25px}.intro{min-height:120px;padding:13px 13px 17px}.intro h1{font-size:39px;margin:10px 0 6px}.intro h1 br{display:none}.intro p{margin:4px 0;max-width:none;font-size:12px}.intro .marker{display:none}.intro-small{font-size:9px}.grid{--columns:2;gap:38px}.board{padding:28px 15px 20px}.board-head{margin:0 19px 29px}.board-head .hand{font-size:20px}.ornament{width:110px}.rope-row{gap:14px}.rope-row:before{left:-8px;right:-8px}.rope-row:after{left:-8px;right:-8px}.polaroid{padding:6px 6px 10px}figcaption{min-height:82px}figcaption h2{font-size:13px}figcaption p{font-size:13px}.toolbar{padding:12px 13px}body:before{background-position:4% center}}
@media(max-width:330px){.grid{padding-inline:0}.rope-row{gap:10px}.intro h1{font-size:34px}}
@media print{.snow{display:none}}
/* The blind emboss belongs to the paper, not to the member photo. */
.polaroid{background-color:#e9e3d7;background-image:linear-gradient(132deg,#faf5eb75,#cabda51c),url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='112' height='112'%3E%3Cfilter id='paper'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.86' numOctaves='3' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23paper)' opacity='.09'/%3E%3C/svg%3E")}
figcaption{display:flex;flex-direction:column;min-height:0;padding:10px 3px 0}
.paper-stamp{align-self:flex-end;display:inline-block;margin:12px 0 1px;font:800 9px Arial,sans-serif;letter-spacing:.14em;color:#c8bdab;text-shadow:-.6px -.7px .35px #fffaf2, .7px 1px .5px #766a5559;white-space:nowrap}
figcaption p{overflow-wrap:anywhere}
@media(max-width:740px){.paper-stamp{font-size:8px;margin-top:9px;letter-spacing:.10em}}

/* Mounted evergreen foliage and a warm mantel display below the board. */
.board-wrap{min-width:0;position:relative}
.board{background:radial-gradient(ellipse at 46% 4%,#4b5540 0%,#293a2d 35%,#172b22 78%);border-color:#43372c #2c211d #201a16 #554538;box-shadow:0 22px 38px #0a0b07bb,inset 0 0 0 1px #090d08bb,inset 0 0 65px #101b11b3;padding-top:48px}
.board:before{opacity:.39}
.ornament{z-index:1;opacity:1;mask-image:linear-gradient(180deg,#000 0%,#000 65%,transparent 100%);filter:brightness(.78) sepia(.14) saturate(.75) drop-shadow(3px 7px 5px #090d08b3);width:185px}
.ornament-left{top:-58px;left:-35px;transform:scaleX(-1) rotate(-17deg)}
.ornament-right{top:-58px;right:-35px;transform:rotate(17deg)}
.ornament-lower{width:145px;bottom:-59px;right:-35px;transform:rotate(-36deg);mask-image:linear-gradient(0deg,#000 38%,#000b 77%,transparent 100%)}
.star{top:21px;right:124px;width:31px;z-index:2;filter:brightness(.83) sepia(.18) drop-shadow(2px 4px 3px #070b08b8)}
.star-string{position:absolute;z-index:1;right:139px;top:0;height:27px;width:1px;background:#a38b64;box-shadow:1px 1px #24261a}
.board-head{margin-bottom:27px}
.fairy-line{position:absolute;z-index:1;top:3px;left:12%;width:76%;height:31px;pointer-events:none;overflow:visible}
.fairy-line path{fill:none;stroke:#251e14;stroke-width:1.3;opacity:.95}
.fairy-line circle{fill:#f8dab0;filter:drop-shadow(0 0 4px #f4c483) drop-shadow(0 0 8px #e0a454)}
.board-foot{position:relative;z-index:2}
.board{padding-bottom:35px;border-bottom-width:13px;border-bottom-color:#51402e;background:radial-gradient(ellipse at 50% 6%,#334d39 0%,#203b2c 38%,#10241b 82%);box-shadow:0 12px 25px #080d0bbd,inset 0 -2px 3px #111e13,inset 0 0 80px #07150b7a}
.board-foot{margin-top:27px;padding-top:10px}
.board:before{opacity:.27}
.ornament{filter:brightness(1.02) saturate(1.06) sepia(.045) drop-shadow(2px 6px 5px #020705aa);mask-image:linear-gradient(180deg,#000 0%,#000 70%,transparent 100%);width:208px}
.ornament-left{top:-66px;left:-36px;transform:scaleX(-1) rotate(-24deg)}
.ornament-right{top:-65px;right:-39px;transform:rotate(19deg)}
.ornament-extra-l{top:-71px;left:8%;width:155px;transform:rotate(90deg);z-index:0;filter:brightness(.83) saturate(1.1) drop-shadow(0 5px 5px #051007b8)}
.ornament-extra-r{top:-76px;right:8%;width:170px;transform:rotate(85deg);z-index:0;filter:brightness(.88) saturate(1.1) drop-shadow(0 5px 5px #051007b8)}
.ornament-lower{bottom:-55px;right:-45px;width:155px}
.ornament-lower-left{bottom:-72px;left:-46px;width:150px;transform:scaleX(-1) rotate(144deg)}
.bauble{position:absolute;z-index:2;width:31px;height:auto;filter:saturate(.65) brightness(.82) drop-shadow(2px 4px 3px #081208b0);pointer-events:none}
.bauble.red{top:47px;left:82px;transform:rotate(-8deg)}
.bauble.gold{top:47px;right:85px;width:28px;transform:rotate(8deg)}
@media(max-width:740px){.bauble.red{top:34px;left:44px;width:21px}.bauble.gold{top:34px;right:44px;width:19px}}
.fairy-line circle{fill:#ffe0a9;filter:drop-shadow(0 0 3px #ffe2a0) drop-shadow(0 0 9px #f1b65c)}
body:before{background:linear-gradient(100deg,rgba(5,10,9,.34),rgba(4,9,7,.59) 58%,rgba(3,8,7,.68)),var(--room-image) center center/cover no-repeat}
.mantel-display{position:relative;display:flex;align-items:flex-end;justify-content:center;gap:clamp(3px,1.6vw,22px);height:clamp(120px,16vw,215px);padding:12px 5% 27px;margin:7px 0 20px;isolation:isolate;overflow:visible;background:radial-gradient(ellipse at 48% 90%,#bc8b4c24,transparent 68%)}
/* The toys stand on one solid shelf. Its shallow top plane is visible behind their feet. */
.mantel-display:before{content:"";position:absolute;left:-1px;right:-1px;bottom:11px;height:24px;background:linear-gradient(180deg,#6d5136 0%,#57402a 26%,#735335 35%,#34261c 40%,#271d16 91%,#1b140e);box-shadow:0 8px 13px #080806b8,inset 0 1px 1px #a486604f;border-radius:1px;z-index:-1}
.mantel-display:after{content:"";position:absolute;left:5%;right:5%;height:8px;bottom:10px;background:#07080780;filter:blur(7px);z-index:-2}
.toy-slot{position:relative;display:flex;align-items:flex-end;justify-content:center;flex:0 1 var(--slot);height:var(--height);min-width:0;transform:translateY(var(--depth,0px))}
.toy-slot:before{content:"";position:absolute;left:50%;bottom:-2px;transform:translateX(-50%);width:var(--foot,64%);height:7px;background:radial-gradient(ellipse,#080805b5 0%,#100d0880 35%,transparent 75%);z-index:-1}
.toy{display:block;width:100%;height:100%;min-width:0;overflow:visible;filter:brightness(.89) saturate(.76) sepia(.035) drop-shadow(2px 1px 1px #070805a9)}
.toy-slot.deer-slot{--slot:17%;--height:87%;--foot:61%;--depth:-2px}
.toy-slot.globe-slot{--slot:19%;--height:73%;--foot:70%;--depth:1px}
.toy-slot.nutcracker-slot{--slot:14%;--height:100%;--foot:47%;--depth:-3px}
.toy-slot.snowman-slot{--slot:16%;--height:66%;--foot:58%;--depth:0px}
.toy-slot.gifts-slot{--slot:22%;--height:56%;--foot:78%;--depth:2px}
.toy.nutcracker{filter:brightness(.88) saturate(.84) drop-shadow(2px 1px 1px #070805a9)}
body.present .board-wrap{max-width:1060px;margin:auto}
@media(max-width:740px){.board{padding-top:38px}.ornament{width:130px}.ornament-left{top:-40px;left:-26px}.ornament-right{top:-40px;right:-26px}.ornament-lower{width:100px;bottom:-40px;right:-28px}.star{right:77px;top:12px;width:24px}.star-string{right:88px;height:19px}.fairy-line{height:24px}.board-head{margin-bottom:29px}.mantel-display{height:clamp(105px,26vw,165px);padding-inline:2%;gap:3px}.toy-slot:before{height:4px}.board{padding-bottom:29px;border-bottom-width:10px}.ornament-extra-l,.ornament-extra-r{width:105px;top:-73px}.ornament-lower-left{width:100px;bottom:-46px;left:-28px}}
/* Real evergreen silhouettes: no repeated rectangular photo crops. */
.ornament{width:clamp(132px,29%,263px);opacity:1;mask-image:none;filter:brightness(.94) saturate(1.23) hue-rotate(13deg) drop-shadow(2px 5px 4px #0711099c);transform-origin:20% 30%}
.ornament-left{top:-26px;left:-28px;transform:rotate(13deg)}
.ornament-right{top:-30px;right:-25px;transform:scaleX(-1) rotate(10deg);transform-origin:75% 35%}
.ornament-extra-l{width:clamp(100px,20%,191px);top:-17px;left:-45px;transform:rotate(68deg);filter:brightness(.84) saturate(1.16) hue-rotate(13deg) drop-shadow(1px 4px 3px #071109b0)}
.ornament-extra-r{width:clamp(100px,20%,191px);top:-25px;right:-50px;transform:scaleX(-1) rotate(58deg);transform-origin:75% 35%;filter:brightness(.81) saturate(1.16) hue-rotate(13deg) drop-shadow(1px 4px 3px #071109b0)}
.ornament-lower{width:clamp(95px,18%,165px);bottom:-12px;right:-42px;transform:scaleX(-1) rotate(24deg);transform-origin:75% 35%;opacity:.90}
.ornament-lower-left{width:clamp(95px,18%,165px);bottom:-17px;left:-29px;transform:rotate(-22deg);opacity:.93}
.hanging-bell{position:absolute;z-index:3;left:8.8%;top:31px;transform:rotate(-12deg);width:clamp(28px,5.7%,52px);height:auto;filter:brightness(.88) saturate(.85) drop-shadow(2px 4px 3px #050b07ae);pointer-events:none}
.star{top:37px;right:9.5%;width:clamp(23px,4.2%,35px)}.star-string{right:11.2%;height:39px}
.board-head{padding-inline:8px;min-height:93px}
.board{padding-bottom:9px}
.board-foot{margin-top:18px;padding-top:5px;position:relative;z-index:3}
/* Miniatures are part of the board itself, with the ledge inside its bottom edge. */
.mantel-display{height:clamp(112px,13vw,158px);padding:8px 7% 13px;margin:7px -16px -8px;z-index:2;gap:clamp(4px,1.3vw,15px);background:radial-gradient(ellipse at 50% 91%,#c3a26f1c,transparent 69%)}
.mantel-display:before{left:0;right:0;bottom:0;height:16px;background:linear-gradient(180deg,#5f4831 0%,#77593b 19%,#392b20 38%,#2d241c 100%);box-shadow:0 3px 5px #070d08a5,inset 0 1px 1px #aa886854}
.mantel-display:after{bottom:-1px}
@media(max-width:740px){.ornament-left{top:-19px;left:-24px;width:37%}.ornament-right{top:-20px;right:-24px;width:37%}.ornament-extra-l,.ornament-extra-r{width:26%;top:-14px}.ornament-extra-l{left:-24px}.ornament-extra-r{right:-24px}.hanging-bell{top:19px;left:10%;width:32px}.star{top:25px;right:10%}.star-string{height:29px;right:13%}.board{padding-bottom:8px}.board-head{min-height:76px}.mantel-display{height:clamp(93px,24vw,125px);margin:6px -10px -8px;padding-inline:5%;gap:3px}}
/* Purpose-built lush festive garland with the bells and ornaments physically among the needles. */
.custom-garland{position:absolute;inset:0 0 auto;width:100%;height:clamp(122px,17vw,205px);object-fit:fill;z-index:1;pointer-events:none;filter:brightness(.94) saturate(.99) drop-shadow(0 5px 5px #070e08a1)}
.board-head{max-width:54%;margin:0 auto 43px;min-height:100px;padding:5px 0 0}
.board-head h2{font-size:clamp(24px,3vw,40px);text-shadow:0 2px 5px #101a12b3}
.board-head .hand{font-size:clamp(19px,2.3vw,26px)}
.fairy-line{left:24%;width:52%;top:5px;z-index:0}
.board{padding-top:49px}
@media(max-width:740px){.custom-garland{height:clamp(100px,31vw,150px)}.board{padding-top:42px}.board-head{max-width:61%;min-height:80px;margin-bottom:30px}.board-head h2{font-size:clamp(20px,5vw,31px);line-height:1.05}.board-head .hand{font-size:clamp(17px,4vw,23px)}}
/* Continuous matched display: no individual photo tiles, shelf contact is in a single image. */
.mantel-display{height:auto;display:flex;justify-content:center;align-items:flex-end;padding:0 0 7px;margin:3px -20px -8px;isolation:isolate;gap:0;background:radial-gradient(ellipse at 49% 100%,#b58b4427,transparent 62%)}
.miniature-arrangement{display:block;width:100%;max-width:970px;height:auto;aspect-ratio:3/1;object-fit:contain;filter:brightness(.96) saturate(.96) drop-shadow(1px 2px 2px #080b07bb)}
.mantel-display:before{height:10px;bottom:0;left:0;right:0;background:linear-gradient(180deg,#725234 0%,#4d3826 38%,#2d231a 90%);box-shadow:0 2px 4px #080b07a6}
.mantel-display:after{bottom:1px}
@media(max-width:740px){.mantel-display{height:auto;padding:0 0 7px;margin:2px -10px -8px;gap:0}.miniature-arrangement{width:100%;height:auto}}
@media print{.mantel-display{display:none}}
</style></head>
<body class="__CLASS__"><div class="snow" aria-hidden="true"></div>
<header class="toolbar"><span class="brand">RUTHLESS</span><div class="tools"><button id="present" type="button">Present Mode</button></div></header>
<main class="scene">
<section class="intro"><div class="intro-small">CHRISTMAS SPECIAL</div><h1>First<br>Christmas.</h1><p>One Christmas, many memories.</p><div class="marker">a little piece of us.</div></section>
<div class="board-wrap"><section class="board" aria-label="Christmas memory board">
<img class="custom-garland" alt="" src="__GARLAND__">

<svg class="fairy-line" viewBox="0 0 640 40" preserveAspectRatio="none" aria-hidden="true"><path d="M0 5 Q160 31 320 14 Q480 31 640 5"/><circle cx="56" cy="13" r="2.5"/><circle cx="118" cy="20" r="2.2"/><circle cx="186" cy="22" r="2.5"/><circle cx="254" cy="19" r="2"/><circle cx="320" cy="14" r="2.5"/><circle cx="386" cy="19" r="2"/><circle cx="454" cy="22" r="2.5"/><circle cx="522" cy="20" r="2.2"/><circle cx="584" cy="13" r="2.5"/></svg>
<header class="board-head"><svg class="chalk" viewBox="0 0 52 52" aria-hidden="true"><path d="M26 2l2 17 16-9-11 16 18 2-18 4 9 16-15-11-2 15-4-16-16 9 11-16-15-3 16-4L8 7l14 11z"/></svg>
<div class="kicker">RUTHLESS</div><h2>The Memory Board</h2><p class="hand">From our circle, with love.</p></header>
<div class="grid">__CARDS__</div>
<footer class="board-foot"><span>FIRST CHRISTMAS · MEMORY ARCHIVE</span><span>__STATUS__</span></footer>
<div class="mantel-display" aria-hidden="true"><img class="miniature-arrangement" alt="" src="__BOTTOM__">
</div></section></div>
</main>
<dialog id="viewer"><button id="close" type="button">Tutup</button><img id="full" alt=""><h3 id="who"></h3><p id="words"></p></dialog>
<button class="exit" id="exit" type="button">Keluar present</button>
<script>
const grid=document.querySelector('.grid'), allCards=Array.from(grid.querySelectorAll('figure.polaroid'));
let lastCols=0;
function layout(){const count=document.body.classList.contains('preview-only')?1:innerWidth>1100?4:innerWidth>740?3:2;if(count===lastCols||!allCards.length)return;lastCols=count;grid.style.setProperty('--columns',String(count));const fragment=document.createDocumentFragment();for(let i=0;i<allCards.length;i+=count){const row=document.createElement('section');row.className='rope-row';allCards.slice(i,i+count).forEach(el=>row.appendChild(el));fragment.appendChild(row)}grid.replaceChildren(fragment)}
layout();window.addEventListener('resize',layout);
const dialog=document.getElementById('viewer'), full=document.getElementById('full');
document.querySelectorAll('.photo-open').forEach(btn=>btn.addEventListener('click',()=>{
 const card=btn.closest('figure');full.src=btn.querySelector('img').src;full.alt=btn.querySelector('img').alt;
 document.getElementById('who').textContent=card.querySelector('h2').textContent;
 document.getElementById('words').textContent=card.querySelector('p').textContent;dialog.showModal();
}));
document.getElementById('close').onclick=()=>dialog.close();
dialog.addEventListener('click',e=>{if(e.target===dialog)dialog.close()});
let animation=0,prev=0,pos=0;
function stop(){cancelAnimationFrame(animation);animation=0;document.body.classList.remove('present');if(document.fullscreenElement)document.exitFullscreen().catch(()=>{})}
function step(t){if(!document.body.classList.contains('present'))return;if(prev)pos+=(t-prev)*.033;prev=t;const end=Math.max(0,document.documentElement.scrollHeight-innerHeight);scrollTo(0,Math.min(pos,end));if(pos<end)animation=requestAnimationFrame(step)}
document.getElementById('present').onclick=async()=>{document.body.classList.add('present');if(document.documentElement.requestFullscreen)try{await document.documentElement.requestFullscreen()}catch(e){}scrollTo(0,0);prev=0;pos=0;if(!matchMedia('(prefers-reduced-motion: reduce)').matches)animation=requestAnimationFrame(step)};
document.getElementById('exit').onclick=stop;document.addEventListener('keydown',e=>{if(e.key==='Escape'&&document.body.classList.contains('present'))stop()});
</script></body></html>'''
    vals={"__FONT__":asset("handwriting.ttf","font/ttf"),"__ROOM__":asset("room.jpg","image/jpeg"),"__GARLAND__":asset("custom_garland.webp","image/webp"),"__BOTTOM__":asset("custom_miniatures.webp","image/webp"),
          "__STATUS__":status,"__SUB__":sub,"__COUNT__":str(count),"__STAMP__":html.escape(fmt),"__CLASS__":"preview-only" if preview else "","__CARDS__":cards}
    # Substitute in one pass so user content cannot be interpreted as a template token.
    import re
    return re.sub(r"__[A-Z]+__",lambda match:vals.get(match.group(0),match.group(0)),template).encode("utf-8")

def render_polaroid(entry):
    """Private native Telegram preview, with textured paper and a blind emboss."""
    from PIL import ImageDraw, ImageFont, ImageOps, ImageFilter, ImageChops
    fonts=ASSETS.parent/"fonts"
    W=720
    photo_h=int(round(680/ratio_for(entry)))
    meas=ImageDraw.Draw(Image.new("RGB",(1,1)))
    fsmall=ImageFont.truetype(str(fonts/"Inter_700Bold.ttf"),19)
    kind="TOGETHER" if entry.get("kind")=="together" else "MY CHRISTMAS"
    name=str(entry.get("display_name") or "Member")[:64]
    for size in range(37,19,-1):
        fn=ImageFont.truetype(str(fonts/"Inter_700Bold.ttf"),size)
        if meas.textlength(name,font=fn)<=660:break
    while name and meas.textlength(name,font=fn)>660:name=name[:-1]
    caption=str(entry.get("caption") or "")[:120]
    def wrap(s,font):
        result=[];line=""
        for char in s:
            if char=="\n":
                result.append(line);line="";continue
            candidate=line+char
            if meas.textlength(candidate,font=font)>655 and line:
                k=line.rfind(" ")
                if k>0:
                    result.append(line[:k]);line=line[k+1:]+char
                else:
                    result.append(line);line=char
            else:line=candidate
        if line:result.append(line)
        return result
    fc=ImageFont.truetype(str(fonts/"NotoSerifDisplay-Regular.ttf"),31)
    lines=wrap(caption,fc)
    line_h=38
    # Let the paper follow the text, rather than leave a giant empty footer.
    stamp_y=photo_h+128+max(1,len(lines))*line_h+20
    H=stamp_y+49
    paper=Image.new("RGB",(W,H),"#eae4d8")
    grain=Image.effect_noise((W,H),17).convert("RGB")
    paper=Image.blend(paper,grain,.10)
    d=ImageDraw.Draw(paper)
    with Image.open(io.BytesIO(entry["photo"])) as src:
        photo=ImageOps.contain(src.convert("RGB"),(680,photo_h),Image.Resampling.LANCZOS)
    d.rectangle((20,20,699,19+photo_h),fill="#d9d3c7")
    paper.paste(photo,(20+(680-photo.width)//2,20+(photo_h-photo.height)//2))
    d.text((27,photo_h+37),kind,font=fsmall,fill="#5a705d")
    d.text((27,photo_h+67),name,font=fn,fill="#252a25")
    for i,line in enumerate(lines):
        d.text((27,photo_h+126+i*line_h),line,font=fc,fill="#32392c")
    # Offset light and shadow masks mimic a pressed, inkless logo.
    stamp_font=ImageFont.truetype(str(fonts/"Inter_700Bold.ttf"),22)
    stamp="R U T H L E S S"
    mask=Image.new("L",(W,H))
    md=ImageDraw.Draw(mask)
    x=690-int(md.textlength(stamp,font=stamp_font))
    md.text((x,stamp_y),stamp,font=stamp_font,fill=255)
    light=ImageChops.subtract(ImageChops.offset(mask,-1,-1),mask).filter(ImageFilter.GaussianBlur(.45))
    shade=ImageChops.subtract(ImageChops.offset(mask,1,2),mask).filter(ImageFilter.GaussianBlur(.65))
    paper.paste("#fff8e8",(0,0,W,H),light)
    paper.paste("#9c8e76",(0,0,W,H),shade.point(lambda v:int(v*.65)))
    paper.paste("#d6cdbb",(0,0,W,H),mask.point(lambda v:int(v*.48)))
    out=io.BytesIO();paper.save(out,"JPEG",quality=93,optimize=True)
    return out.getvalue()
