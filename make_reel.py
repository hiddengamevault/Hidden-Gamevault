#!/usr/bin/env python3
"""Render a Reel from reel.json: one 1080x1920 scene card per scene, joined into one mp4.
Usage: python3 make_reel.py reel.json out.mp4
Safe zone: content stays inside x 80..850, y 230..1440 (Instagram UI covers the rest)."""
import json, os, subprocess, sys, tempfile
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
BG, PANEL, GOLD, TEXT, MUTED = (14, 18, 32), (21, 27, 48), (232, 184, 75), (242, 244, 248), (169, 177, 192)
HERE = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(HERE, "InterDisplay-Bold.otf")
FONT_REG = os.path.join(HERE, "Inter-Regular.otf")
X0, X1, Y0, Y1 = 80, 850, 230, 1440

def fit(draw, text, path, size, maxw):
    while size > 40:
        f = ImageFont.truetype(path, size)
        if draw.textlength(text, font=f) <= maxw:
            return f
        size -= 4
    return ImageFont.truetype(path, 40)

def card(s, handle, idx, total):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    cx = (X0 + X1) // 2
    maxw = X1 - X0
    y = 560
    if s.get("kicker"):
        k = s["kicker"]
        f = fit(d, k, FONT, 56 if len(k) > 2 else 150, maxw)
        d.text((cx, y), k, font=f, fill=MUTED if len(k) > 2 else GOLD, anchor="mm")
        y += 150 if len(k) <= 2 else 110
    big = s["big"]
    f = fit(d, big, FONT, 190, maxw)
    d.text((cx, y + 120), big, font=f, fill=GOLD if s.get("accent") else TEXT, anchor="mm")
    y += 300
    if s.get("sub"):
        f = fit(d, s["sub"], FONT, 96, maxw)
        d.text((cx, y), s["sub"], font=f, fill=TEXT, anchor="mm")
        y += 130
    if s.get("tag"):
        f = fit(d, s["tag"], FONT, 56, maxw - 80)
        tw = d.textlength(s["tag"], font=f)
        d.rounded_rectangle((cx - tw/2 - 36, y - 48, cx + tw/2 + 36, y + 48), radius=24, fill=PANEL, outline=GOLD, width=4)
        d.text((cx, y), s["tag"], font=f, fill=GOLD, anchor="mm")
    # progress dots
    for i in range(total):
        r = 9
        x = cx - (total - 1) * 24 + i * 48
        d.ellipse((x - r, 1340 - r, x + r, 1340 + r), fill=GOLD if i == idx else (60, 68, 92))
    f = ImageFont.truetype(FONT_REG, 40)
    d.text((cx, 1400), handle, font=f, fill=MUTED, anchor="mm")
    return im

def main(spec_path, out):
    spec = json.load(open(spec_path))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    fps = spec.get("fps", 30)
    tmp = tempfile.mkdtemp()
    files = []
    n = len(spec["scenes"])
    for i, s in enumerate(spec["scenes"]):
        png = os.path.join(tmp, f"s{i}.png")
        card(s, spec.get("handle", ""), i, n).save(png)
        part = os.path.join(tmp, f"p{i}.tmp.mp4")
        dur = float(s["dur"])
        vf = f"format=yuv420p,loop=-1:1,trim=duration={dur},fade=t=in:st=0:d=0.2,fade=t=out:st={dur-0.2}:d=0.2"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", png, "-vf", vf,
                        "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", str(fps), part], check=True)
        final = part.replace(".tmp.mp4", ".mp4")
        os.rename(part, final)
        files.append(final)
    lst = os.path.join(tmp, "list.txt")
    open(lst, "w").write("".join(f"file '{p}'\n" for p in files))
    tmp_out = out + ".tmp.mp4"
    # Instagram API wants: moov atom first (faststart), no edit list, AAC audio. Add a silent AAC track.
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest",
                    "-movflags", "+faststart", "-use_editlist", "0", tmp_out], check=True)
    os.rename(tmp_out, out)
    print("wrote", out)

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
