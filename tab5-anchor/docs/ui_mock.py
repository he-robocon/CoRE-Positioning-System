from PIL import Image, ImageDraw, ImageFont
F = "/usr/share/fonts/truetype/google-fonts/ofl/montserrat/Montserrat[wght].ttf"
def font(sz):
    f = ImageFont.truetype(F, sz)
    try: f.set_variation_by_name("Medium")
    except Exception: pass
    return f
BG=(0x10,0x18,0x20); WHITE=(255,255,255); RED=(0xFF,0x60,0x60); GREEN=(0x60,0xFF,0x90); AMBER=(0xFF,0xC0,0x40); BLUE=(0x21,0x96,0xF3)
def lines(d, x, y, text, f, col, lh):
    for i, t in enumerate(text.split("\n")):
        d.text((x, y + i*lh), t, font=f, fill=col)
def button(d, x, y, w, text):
    d.rounded_rectangle((x, y, x+w, y+90), radius=14, fill=BLUE)
    f=font(28); tw=d.textlength(text, font=f)
    d.text((x+(w-tw)/2, y+45), text, font=f, fill=WHITE, anchor="lm")
def screen(st, landscape=False):
    W,H = (1280,720) if landscape else (720,1280)
    im = Image.new("RGB",(W,H),BG); d=ImageDraw.Draw(im)
    d.text((30,30), f"ANCHOR {st['id']}", font=font(48), fill=WHITE)
    if st['ok']:
        d.text((30,110), f"{st['role']}   master={st['master']}   {'SYNC OK' if st['sync'] else 'NO SYNC'}", font=font(28), fill=GREEN if st['sync'] else AMBER)
    else:
        d.text((30,110), "UWB NOT READY", font=font(28), fill=RED)
    d.text((30,170), f"TX {st['tx']} Hz   late {st['late']}   skip {st['skip']}   rx_err {st['rxerr']}", font=font(28), fill=WHITE)
    rx = "\n".join(f"A{a}  {hz:4d} Hz  {p:6.1f} dBm" for a,hz,p in st['rx']) or "(no anchor received)"
    lines(d,30,230,rx,font(28),WHITE,34)
    yi = 600 if landscape else 560
    d.text((30,yi), f"DEV_ID 0x{st['devid']:08X}   code 9   ant 16385/16385   cfg_ver 1", font=font(20), fill=WHITE)
    if not st['ok']: d.text((30, 640 if landscape else 610), st['err'], font=font(28), fill=RED)
    bx,by = (680,30) if landscape else (30,700)
    button(d,bx,by,160,"ID -"); d.text((bx+190,by+28), f"new ID: {st['newid']}", font=font(28), fill=WHITE); button(d,bx+390,by,160,"ID +")
    button(d,bx,by+120,550,"SAVE & REBOOT")
    return im
S = [
 dict(id=0,ok=True,role="MASTER",master=0,sync=True,tx=20,late=0,skip=0,rxerr=0,rx=[(1,20,-66.3),(2,20,-72.1),(3,20,-68.9)],devid=0xDECA0302,newid=0,err=""),
 dict(id=2,ok=True,role="SLAVE",master=0,sync=True,tx=20,late=0,skip=0,rxerr=1,rx=[(0,20,-71.8),(1,19,-67.5),(3,20,-66.0)],devid=0xDECA0302,newid=2,err=""),
 dict(id=3,ok=True,role="MASTER",master=3,sync=True,tx=20,late=0,skip=0,rxerr=0,rx=[],devid=0xDECA0302,newid=3,err=""),
 dict(id=1,ok=False,role="",master=-1,sync=False,tx=0,late=0,skip=0,rxerr=0,rx=[],devid=0x00000000,newid=1,err="UWB: chip not found (check wiring/power)"),
]
caps=["Anchor 0 (master)","Anchor 2 (synced)","Anchor 3 (alone -> self master)","Anchor 1 (UWB init error)"]
ims=[screen(s) for s in S]
sc=0.42; w=int(720*sc); h=int(1280*sc); pad=24; top=50
out=Image.new("RGB",(pad+(w+pad)*4, top+h+pad),(245,245,245)); d=ImageDraw.Draw(out)
for i,(im,c) in enumerate(zip(ims,caps)):
    x=pad+i*(w+pad); out.paste(im.resize((w,h),Image.LANCZOS),(x,top)); d.rectangle((x-1,top-1,x+w,top+h),outline=(60,60,60))
    d.text((x,14),c,font=ImageFont.truetype(F,20),fill=(30,30,30))
out.save("/mnt/user-data/outputs/tab5_ui_mockup_portrait.png")
screen(S[1],landscape=True).resize((960,540),Image.LANCZOS).save("/mnt/user-data/outputs/tab5_ui_mockup_landscape.png")
print("ok")
