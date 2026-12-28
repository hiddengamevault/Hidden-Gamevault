#!/usr/bin/env python3
"""Render a Reel from reel.json: one 1080x1920 animated scene per scene, joined into one mp4.
Usage: python3 make_reel.py reel.json out.mp4
Default style "type": text types out letter by letter with a cursor. Style "pop": words pop in, numbers count up. Both end with a slow push-in. Text stays inside x 160..920
(centred; Instagram's right-hand buttons sit past ~950) and y 230..1440."""
import json, os, re, subprocess, sys, tempfile, time
from PIL import Image, ImageDraw, ImageFont
import voice

W, H = 1080, 1920
BG, PANEL, GOLD, TEXT, MUTED = (14, 18, 32), (21, 27, 48), (232, 184, 75), (242, 244, 248), (169, 177, 192)
DOT = (60, 68, 92)
HERE = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(HERE, "InterDisplay-Bold.otf")
FONT_REG = os.path.join(HERE, "Inter-Regular.otf")
X0, X1, Y0, Y1 = 160, 920, 230, 1440
CX = (X0 + X1) // 2
MAXW = X1 - X0
STEP = 0.11     # seconds between words
WORD_IN = 0.22  # seconds for one word to land
COUNT = 0.55    # seconds for a number to count up
CPS = 36        # typewriter: characters per second
GAP = 0.12      # typewriter: pause between lines
NUM = re.compile(r"^(\$?)(\d[\d,]*(?:\.\d+)?)(%?)$")

def font_fit(d, text, path, size, maxw, floor=40):
    while size > floor:
        f = ImageFont.truetype(path, size)
        if d.textlength(text, font=f) <= maxw:
            return f
        size -= 4
    return ImageFont.truetype(path, floor)

def split_two(words):
    best, cut = None, 1
    for i in range(1, len(words)):
        a, b = len(" ".join(words[:i])), len(" ".join(words[i:]))
        if best is None or abs(a - b) < best:
            best, cut = abs(a - b), i
    return [" ".join(words[:cut]), " ".join(words[cut:])]

def lerp(a, b, u):
    return tuple(int(a[i] + (b[i] - a[i]) * u) for i in range(3))

def ease(u):
    u = max(0.0, min(1.0, u))
    return 1 - (1 - u) ** 3

def layout(s, d, first=False):
    """Return a list of words: dict(text, font, color, x, y, t0) plus an optional tag box."""
    words, t = [], 0.0
    y = 560
    def add_line(line, f, color, ycen, role="body"):
        nonlocal t
        parts = line.split(" ")
        space = d.textlength(" ", font=f)
        widths = [d.textlength(p, font=f) for p in parts]
        x = CX - (sum(widths) + space * (len(parts) - 1)) / 2
        for p, w in zip(parts, widths):
            words.append(dict(text=p, font=f, color=color, x=x + w / 2, y=ycen, t0=t, role=role))
            x += w + space
            t += STEP
    k = s.get("kicker")
    if k:
        if len(k) <= 2:
            add_line(k, ImageFont.truetype(FONT, 150), GOLD, y, "kicker"); y += 150
        else:
            add_line(k, font_fit(d, k, FONT, 56, MAXW), MUTED, y, "kicker"); y += 110
        t += 0.05
    big = s["big"]
    color = GOLD if s.get("accent") else TEXT
    f = font_fit(d, big, FONT, 190, MAXW)
    if f.size < 130 and " " in big:
        lines = split_two(big.split(" "))
        f = min((font_fit(d, ln, FONT, 170, MAXW) for ln in lines), key=lambda x: x.size)
        lh = int(f.size * 1.08)
        y0 = y + 120 - lh // 2
        for j, ln in enumerate(lines):
            add_line(ln, f, color, y0 + j * lh)
        y += 300 + lh // 2
    else:
        add_line(big, f, color, y + 120)
        y += 300
    tag = None
    if s.get("sub"):
        add_line(s["sub"], font_fit(d, s["sub"], FONT, 96, MAXW), TEXT, y)
        y += 130
    if s.get("tag"):
        tf = font_fit(d, s["tag"], FONT, 56, MAXW - 80)
        tag = dict(text=s["tag"], font=tf, y=y, t0=t + 0.05, w=d.textlength(s["tag"], font=tf))
    if first:
        # opening scene: the number lands first (it is what stops the scroll), the kicker after
        body = [w for w in words if w["role"] != "kicker"]
        kick = [w for w in words if w["role"] == "kicker"]
        tt = 0.0
        for w in body + kick:
            w["t0"] = tt
            tt += STEP
        if tag:
            tag["t0"] = tt + 0.05
    return words, tag

def type_lines(words, tag, lead_first=False):
    """Group words into lines and give each line a start time; lines type one after another."""
    lines = []
    for w in sorted(words, key=lambda w: w["t0"]):
        if lines and lines[-1]["y"] == w["y"] and lines[-1]["font"] is w["font"]:
            ln = lines[-1]
            ln["text"] += " " + w["text"]
        else:
            lines.append(dict(text=w["text"], font=w["font"], color=w["color"], y=w["y"],
                              left=w["x"], first_w=w))
    t = 0.0
    for ln in lines:
        fw = ln["first_w"]
        ln["left"] = fw["x"] - fw["font"].getlength(fw["text"]) / 2
        ln["t0"] = t
        t += len(ln["text"]) / CPS + GAP
    if tag:
        tag["t0"] = t
    return lines

def number_at(text, u):
    m = NUM.match(text)
    if not m or u >= 1:
        return text
    pre, num, suf = m.groups()
    val = float(num.replace(",", ""))
    cur = val * ease(u)
    if "." in num:
        dec = len(num.split(".")[1])
        out = f"{cur:,.{dec}f}" if "," in num else f"{cur:.{dec}f}"
    else:
        out = f"{int(round(cur)):,}" if "," in num else str(int(round(cur)))
    return pre + out + suf

def draw_typed(d, lines, tag, t):
    cursor = None
    for ln in lines:
        n = int((t - ln["t0"]) * CPS)
        if n <= 0:
            break
        txt = ln["text"][:n]
        d.text((ln["left"], ln["y"]), txt, font=ln["font"], fill=ln["color"], anchor="lm")
        cursor = (ln, d.textlength(txt, font=ln["font"]), n < len(ln["text"]))
    if tag:
        n = int((t - tag["t0"]) * CPS)
        if n > 0:
            e = ease(min(1.0, (t - tag["t0"]) / 0.15))
            hw, y = tag["w"] / 2 + 36, tag["y"]
            d.rounded_rectangle((CX - hw, y - 48, CX + hw, y + 48), radius=24,
                                fill=lerp(BG, PANEL, e), outline=lerp(BG, GOLD, e), width=4)
            d.text((CX - tag["w"] / 2, y), tag["text"][:n], font=tag["font"], fill=GOLD, anchor="lm")
            cursor = None
    if cursor:
        ln, w, typing = cursor
        if typing or int(t * 2.5) % 2 == 0:   # solid while typing, blinking when the line is done
            h = ln["font"].size * 0.78
            x = ln["left"] + w + 8
            d.rectangle((x, ln["y"] - h / 2, x + max(6, ln["font"].size // 14), ln["y"] + h / 2), fill=GOLD)

def draw_frame(s, words, tag, idx, total, handle, t, dur, first, lines=None, gauge=None, T=0.0):
    im = background(T + t)
    if gauge:
        draw_gauge(im, gauge, t + (0.30 if first else 0.0))
    d = ImageDraw.Draw(im)
    lead = 0.30 if first else 0.0   # first scene: first word already landing on frame 0
    if lines is not None:
        draw_typed(d, lines, tag, t + lead)
        words, tag = [], None
    for w in words:
        u = (t + lead - w["t0"]) / WORD_IN
        if u <= 0:
            continue
        e = ease(u)
        txt = number_at(w["text"], (t + lead - w["t0"]) / COUNT)
        d.text((w["x"], w["y"] + 46 * (1 - e)), txt, font=w["font"], fill=lerp(BG, w["color"], e), anchor="mm")
    if tag:
        u = (t + lead - tag["t0"]) / WORD_IN
        if u > 0:
            e = ease(u)
            hw = (tag["w"] / 2 + 36) * (0.7 + 0.3 * e)
            y = tag["y"]
            d.rounded_rectangle((CX - hw, y - 48, CX + hw, y + 48), radius=24,
                                fill=lerp(BG, PANEL, e), outline=lerp(BG, GOLD, e), width=4)
            d.text((CX, y), number_at(tag["text"].split(" ")[0], (t + lead - tag["t0"]) / COUNT) +
                   ("" if " " not in tag["text"] else " " + tag["text"].split(" ", 1)[1]),
                   font=tag["font"], fill=lerp(BG, GOLD, e), anchor="mm")
    for i in range(total):
        r, x = 9, CX - (total - 1) * 24 + i * 48
        d.ellipse((x - r, 1340 - r, x + r, 1340 + r), fill=GOLD if i == idx else DOT)
    d.text((CX, 1400), handle, font=ImageFont.truetype(FONT_REG, 40), fill=MUTED, anchor="mm")
    # gentle push-in over the whole scene
    sc = 1.0 + 0.025 * (t / max(0.01, dur))
    if sc > 1.001:
        w2, h2 = int(W * sc), int(H * sc)
        im = im.resize((w2, h2), Image.BILINEAR).crop(((w2 - W) // 2, (h2 - H) // 2, (w2 - W) // 2 + W, (h2 - H) // 2 + H))
    return im


# ---------- graphics: moving background + rating gauge ----------
import math, random
PURPLE = (120, 92, 220)
PCT = re.compile(r"^(\d{1,3})% POSITIVE$")
_BG_CACHE = {}

def _glow(size, color, peak):
    g = Image.new("RGBA", (size // 4, size // 4), (0, 0, 0, 0))
    px = g.load()
    c = size // 8
    for yy in range(size // 4):
        for xx in range(size // 4):
            r = math.hypot(xx - c, yy - c) / c
            if r < 1:
                px[xx, yy] = color + (int(peak * (1 - r) ** 2),)
    return g.resize((size, size), Image.BILINEAR)

def background(T):
    """Dark base, two slow glows and drifting pixel squares. T = time since the reel started."""
    if "base" not in _BG_CACHE:
        base = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(base)
        for yy in range(0, H, 8):
            u = yy / H
            d.rectangle((0, yy, W, yy + 8), fill=lerp(BG, (24, 22, 48), u * 0.9))
        _BG_CACHE["base"] = base
        _BG_CACHE["g1"] = _glow(900, PURPLE, 70)
        _BG_CACHE["g2"] = _glow(700, GOLD, 34)
        rnd = random.Random(7)
        _BG_CACHE["parts"] = [(rnd.uniform(0, W), rnd.uniform(0, H), rnd.choice([6, 8, 10, 12]),
                               rnd.uniform(18, 46), rnd.choice([GOLD, PURPLE, TEXT]), rnd.uniform(0.10, 0.28))
                              for _ in range(34)]
    im = _BG_CACHE["base"].copy()
    g1, g2 = _BG_CACHE["g1"], _BG_CACHE["g2"]
    im.paste(g1, (int(-200 + 120 * math.sin(T * 0.35)), int(150 + 90 * math.cos(T * 0.27))), g1)
    im.paste(g2, (int(560 + 100 * math.cos(T * 0.31)), int(1150 + 80 * math.sin(T * 0.4))), g2)
    d = ImageDraw.Draw(im)
    for x, y, sz, sp, col, a in _BG_CACHE["parts"]:
        yy = (y - sp * T) % (H + 40) - 20
        xx = x + 10 * math.sin(T * 0.8 + y)
        d.rectangle((xx, yy, xx + sz, yy + sz), fill=lerp(BG, col, a))
    return im

def ring(size, thick, frac):
    """Antialiased ring gauge as an RGBA image: grey track, gold arc from 12 o'clock."""
    S = size * 2
    track = Image.new("L", (S, S), 0)
    arc = Image.new("L", (S, S), 0)
    box = (thick, thick, S - thick, S - thick)
    ImageDraw.Draw(track).ellipse(box, outline=255, width=thick * 2)
    if frac > 0.001:
        da = ImageDraw.Draw(arc)
        da.arc(box, -90, -90 + 360 * frac, fill=255, width=thick * 2)
    track = track.resize((size, size), Image.LANCZOS)
    arc = arc.resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), DOT + (0,))
    out.putalpha(track)
    goldl = Image.new("RGBA", (size, size), GOLD + (0,))
    goldl.putalpha(arc)
    out.alpha_composite(goldl)
    return out

def gauge_layout(s, d, first):
    """For scenes whose big or sub reads 'NN% POSITIVE': title on top, a ring gauge, reviews below."""
    big, sub = s.get("big", ""), s.get("sub", "")
    mb, ms = PCT.match(big), PCT.match(sub)
    if not (mb or ms):
        return None
    pct = int((mb or ms).group(1))
    title = "" if mb else big
    below = sub if mb else ""
    words, t = [], 0.0
    def add_line(line, f, color, ycen, role="body"):
        nonlocal t
        parts = line.split(" ")
        space = d.textlength(" ", font=f)
        widths = [d.textlength(p, font=f) for p in parts]
        x = CX - (sum(widths) + space * (len(parts) - 1)) / 2
        for p, w in zip(parts, widths):
            words.append(dict(text=p, font=f, color=color, x=x + w / 2, y=ycen, t0=t, role=role))
            x += w + space
            t += STEP
    y = 330
    k = s.get("kicker")
    if k:
        if len(k) <= 2:
            add_line("#" + k, ImageFont.truetype(FONT, 96), GOLD, y, "kicker")
        else:
            add_line(k, font_fit(d, k, FONT, 54, MAXW), MUTED, y, "kicker")
        y += 120
    gy = 800
    if title:
        f = font_fit(d, title, FONT, 120, MAXW)
        if f.size < 92 and " " in title:
            lines = split_two(title.split(" "))
            f = min((font_fit(d, ln, FONT, 110, MAXW) for ln in lines), key=lambda x: x.size)
            lh = int(f.size * 1.1)
            for j, ln in enumerate(lines):
                add_line(ln, f, TEXT, y + 20 + j * lh)
            y += 20 + lh * 2
        else:
            add_line(title, f, TEXT, y + 30)
            y += 120
        gy = max(gy, y + 235)
    R = 200
    by = gy + R + 85
    if below:
        add_line(below, font_fit(d, below, FONT, 76, MAXW), TEXT, by)
        by += 110
    tag = None
    if s.get("tag"):
        tf = font_fit(d, s["tag"], FONT, 56, MAXW - 80)
        tag = dict(text=s["tag"], font=tf, y=by if not below else by, t0=0, w=d.textlength(s["tag"], font=tf))
    g = dict(pct=pct, cx=CX, cy=gy, R=R, thick=34, t0=0.0,
             fnum=ImageFont.truetype(FONT, 128), flab=ImageFont.truetype(FONT, 40))
    return words, tag, g

def draw_gauge(im, g, t):
    u = ease((t - g["t0"]) / 1.0) if t > g["t0"] else 0.0
    if t <= g["t0"] - 0.0 and u == 0:
        a = 0.0
    else:
        a = min(1.0, (t - g["t0"]) / 0.15 + 0.0001)
    if a <= 0:
        return
    size = g["R"] * 2 + g["thick"] * 2
    rg = ring(size, g["thick"], g["pct"] / 100 * u)
    if a < 1:
        rg.putalpha(rg.getchannel("A").point(lambda v: int(v * a)))
    im.paste(rg, (int(g["cx"] - size / 2), int(g["cy"] - size / 2)), rg)
    d = ImageDraw.Draw(im)
    d.text((g["cx"], g["cy"] - 18), f"{int(round(g['pct'] * u))}%", font=g["fnum"], fill=lerp(BG, GOLD, a), anchor="mm")
    d.text((g["cx"], g["cy"] + 78), "POSITIVE", font=g["flab"], fill=lerp(BG, MUTED, a), anchor="mm")

# ---------- footage: Steam trailer clips (only when a scene has "appid") ----------
CUT = 1.3            # seconds per cut inside a footage scene
WIN = 1.5            # analysed window length
FG_Y, FG_H = 420, 1000
CAP_Y = 1240          # spoken captions: low on the footage, above the pill
_TRAILERS, _WINDOWS, _CURSOR = {}, {}, {}

def _steam_trailer_url(appid):
    import urllib.request
    req = urllib.request.Request(f"https://store.steampowered.com/api/appdetails?appids={appid}&cc=us&l=english",
                                 headers={"User-Agent": "Mozilla/5.0"})
    data = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
    movies = ((data.get(str(appid)) or {}).get("data") or {}).get("movies") or []
    movies.sort(key=lambda m: not m.get("highlight"))
    for m in movies:
        url = (m.get("mp4") or {}).get("max") or m.get("hls_h264") or m.get("dash_h264") or m.get("dash_av1")
        if url:
            return url
    return None

def get_trailer(appid, tmp):
    if appid in _TRAILERS:
        return _TRAILERS[appid]
    path = None
    local = os.path.join(os.environ.get("TRAILER_DIR", os.path.join(HERE, "trailers")), f"{appid}.mp4")
    if os.path.exists(local):
        path = local
    else:
        url = _steam_trailer_url(appid)
        if url:
            path = os.path.join(tmp, f"trailer_{appid}.mp4")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-t", "150", "-i", url, "-map", "0:v:0", "-map", "0:a:0?", "-c:a", "aac",
                            "-vf", "scale=-2:1080", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", path],
                           check=True, timeout=600)
    _TRAILERS[appid] = path
    return path

def motion_windows(path):
    """Score 1.5 s windows by how much the picture moves. Skip logos at the start and the end card,
    dark frames, near-still frames and windows that contain a hard cut."""
    fps_a, w, h = 10, 64, 36
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-vf", f"fps={fps_a},scale={w}:{h},format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    n = len(raw) // (w * h)
    frames = [raw[i * w * h:(i + 1) * w * h] for i in range(n)]
    diff, bright, flat = [0.0] * n, [0.0] * n, [False] * n
    for i in range(n):
        f = frames[i]
        bright[i] = sum(f) / len(f)
        var = sum((v - bright[i]) ** 2 for v in f) / len(f)
        flat[i] = var < 64            # plain colour or fade: no picture to show
        if i:
            g = frames[i - 1]
            diff[i] = sum(abs(a - b) for a, b in zip(f, g)) / len(f)
    span = int(WIN * fps_a)
    skip_head, skip_tail = 2 * fps_a, 4 * fps_a
    scored = []
    for s in range(max(1, skip_head), max(1, n - skip_tail - span)):
        seg = diff[s + 1:s + span]
        if not seg:
            continue
        if max(seg) > 45:            # hard cut inside: two shots glued together
            continue
        if any(flat[s:s + span]):
            continue
        b = sum(bright[s:s + span]) / span
        if b < 22:                    # black or near-black
            continue
        m = sum(seg) / len(seg)
        if m < 1.2:                   # still title card
            continue
        dim = min(bright[s:s + span])   # a phone screen eats dark footage: prefer brighter shots
        scored.append((min(m, 14) * min(1.0, dim / 70) ** 1.5, s / fps_a))
    scored.sort(reverse=True)
    picked = []
    for m, t in scored:
        if all(abs(t - u) >= WIN for _, u in picked):
            picked.append((m, t))
    if not picked:                     # fall back to evenly spaced windows
        dur = n / fps_a
        picked = [(0, t) for t in [dur * k / 6 for k in range(1, 6)]]
    return [t for _, t in picked]

def next_windows(appid, k):
    ws = _WINDOWS[appid]
    c = _CURSOR.get(appid, 0)
    out = [ws[(c + j) % len(ws)] for j in range(k)]
    _CURSOR[appid] = c + k
    return out

def footage_frames(path, start, length, fps):
    vf = (f"[0:v]fps={fps},split[a][b];"
          f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:2,eq=brightness=-0.28[bg];"
          f"[b]scale=-2:{FG_H},crop={W}:{FG_H}[fg];[bg][fg]overlay=0:{FG_Y},format=rgb24")
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{length:.3f}", "-i", path,
                          "-filter_complex", vf, "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = W * H * 3
    try:
        while True:
            b = p.stdout.read(size)
            if len(b) < size:
                break
            yield Image.frombytes("RGB", (W, H), b)
    finally:
        p.kill()
        p.wait()

def outlined(d, xy, text, font, fill, stroke=None):
    d.text(xy, text, font=font, fill=fill, anchor="mm",
           stroke_width=stroke if stroke is not None else max(4, font.size // 12), stroke_fill=(0, 0, 0))

def draw_captions(d, s, t, cap_y=None):
    """Spoken words, two or three at a time; the word being said is gold."""
    groups = s.get("captions") or []
    now = None
    for g in groups:
        if g[0][1] <= t + 0.03:
            now = g
    if not now:
        return
    txt = [w[0].strip(".,!?").upper() if len(w[0]) > 1 else w[0].upper() for w in now]
    f = font_fit(d, " ".join(txt), FONT, 96, MAXW)
    sp = d.textlength(" ", font=f)
    x = CX - (sum(d.textlength(w, font=f) for w in txt) + sp * (len(txt) - 1)) / 2
    cur = max((i for i, w in enumerate(now) if w[1] <= t + 0.03), default=0)
    for i, w in enumerate(txt):
        d.text((x, cap_y or CAP_Y), w, font=f, fill=GOLD if i == cur else (255, 255, 255), anchor="lm",
               stroke_width=max(6, f.size // 10), stroke_fill=(0, 0, 0))
        x += d.textlength(w, font=f) + sp

def footage_overlay(im, s, t, first, handle):
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    a = ease(t / 0.22)
    lift = int(30 * (1 - a))
    if first:
        k = s.get("kicker", "")
        if k:
            outlined(d, (CX, 290 + lift), k, font_fit(d, k, FONT, 64, MAXW), (255, 255, 255))
        big = s.get("big", "")
        f = font_fit(d, big, FONT, 150, MAXW)
        if f.size < 104 and " " in big:
            l1, l2 = split_two(big.split(" "))
            f = min((font_fit(d, x, FONT, 130, MAXW) for x in (l1, l2)), key=lambda x: x.size)
            outlined(d, (CX, 390 + lift), l1, f, GOLD)
            outlined(d, (CX, 390 + int(f.size * 1.05) + lift), l2, f, GOLD)
        else:
            outlined(d, (CX, 400 + lift), big, f, GOLD)
    else:
        k = s.get("kicker", "")
        title = s.get("big", "")
        if k and len(k) <= 2:
            title = f"{k}. {title}"
        f = font_fit(d, title, FONT, 104, MAXW)
        if f.size < 76 and " " in title:
            l1, l2 = split_two(title.split(" "))
            f = min((font_fit(d, x, FONT, 96, MAXW) for x in (l1, l2)), key=lambda x: x.size)
            outlined(d, (CX, 280 + lift), l1, f, (255, 255, 255))
            outlined(d, (CX, 280 + int(f.size * 1.08) + lift), l2, f, (255, 255, 255))
        else:
            outlined(d, (CX, 330 + lift), title, f, (255, 255, 255))
    # rating pill under the footage band
    parts = [x for x in (s.get("sub", ""), s.get("tag", "")) if x and not (first and x == s.get("big"))]
    if parts and t > 0.35:
        u = ease((t - 0.35) / 0.2)
        txt = "  ·  ".join(parts)
        pf = font_fit(d, txt, FONT, 50, MAXW - 60)
        tw = d.textlength(txt, font=pf)
        y = FG_Y + FG_H - 10
        d.rounded_rectangle((CX - tw / 2 - 34, y - 46, CX + tw / 2 + 34, y + 46), radius=46,
                            fill=(14, 18, 32, int(235 * u)), outline=GOLD + (int(255 * u),), width=4)
        d.text((CX, y), txt, font=pf, fill=GOLD + (int(255 * u),), anchor="mm")
    draw_captions(d, s, t)
    d.text((CX, 1505), handle, font=ImageFont.truetype(FONT_REG, 38), fill=(220, 224, 232, 200), anchor="mm")
    if a < 1:
        ov.putalpha(ov.getchannel("A").point(lambda v: int(v * (0.2 + 0.8 * a))))
    im = im.convert("RGBA")
    im.alpha_composite(ov)
    return im.convert("RGB")

# ---------- hand-directed reels: data/directed/<appid>.json ----------
D_Y, D_H, D_CAP = 230, 1250, 1190        # taller picture, captions low on it

def directed_frames(path, start, length, fps, pos, grade=None, zoom=1.0):
    """zoom < 1 shows more of the width (for menus and wide shots), centred over the blurred picture."""
    box = zoom if isinstance(zoom, list) else None     # [x, y, width] in the 1080p trailer: close-up of one spot
    fh = D_H if box else int(D_H * zoom) // 2 * 2
    fy = D_Y + (D_H - fh) // 2
    fg = (f"crop={box[2]}:{round(box[2] * D_H / W)}:{box[0]}:{box[1]},scale={W}:{D_H}:flags=lanczos" if box
          else f"scale=-2:{fh}:flags=lanczos,crop={W}:{fh}:(iw-{W})*{pos}:0")
    g = f",eq={grade}" if grade else ""
    vf = (f"[0:v]fps={fps}{g},split[a][b];"
          f"[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=10:2,scale={W}:{H},eq=brightness=-0.3[bg];"
          f"[b]{fg}[fg];[bg][fg]overlay=0:{fy},format=rgb24")
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{length:.3f}", "-i", path,
                          "-filter_complex", vf, "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = W * H * 3
    try:
        while True:
            b = p.stdout.read(size)
            if len(b) < size:
                break
            yield Image.frombytes("RGB", (W, H), b)
    finally:
        p.kill()
        p.wait()

def directed_overlay(im, s, t, handle):
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    head = s.get("headline")
    if s.get("label"):                      # intro clip with the trailer's own sound
        f = font_fit(d, s["label"], FONT, 116, MAXW)
        outlined(d, (CX, 330), s["label"], f, tuple(s.get("label_color") or (255, 255, 255)))
    elif head:
        l1, l2 = split_two(head.split(" "))
        f = min((font_fit(d, x, FONT, 128, MAXW) for x in (l1, l2)), key=lambda x: x.size)
        outlined(d, (CX, 330), l1, f, GOLD)
        outlined(d, (CX, 330 + int(f.size * 1.08)), l2, f, GOLD)
    elif s.get("title"):
        u = 1.0 if s.get("title_on") else ease(t / 0.2)
        f = font_fit(d, s["title"], FONT, int(128 * (0.8 + 0.2 * u)), MAXW)
        outlined(d, (CX, 330), s["title"], f, (255, 255, 255))
    if s.get("pill"):
        pf = font_fit(d, s["pill"], FONT, 50, MAXW - 60)
        tw = d.textlength(s["pill"], font=pf)
        y = D_Y + D_H - 60
        d.rounded_rectangle((CX - tw / 2 - 34, y - 46, CX + tw / 2 + 34, y + 46), radius=46, fill=(14, 18, 32, 235), outline=GOLD + (255,), width=4)
        d.text((CX, y), s["pill"], font=pf, fill=GOLD + (255,), anchor="mm")
    if not head:
        draw_captions(d, s, t, s.get("cap_y") or D_CAP)
    d.text((CX, 1535), handle, font=ImageFont.truetype(FONT_REG, 38), fill=(220, 224, 232, 200), anchor="mm")
    im = im.convert("RGBA")
    im.alpha_composite(ov)
    return im.convert("RGB")

def render_directed_scene(s, handle, dur, fps, enc_stdin, tmp):
    path = get_trailer(int(s["appid"]), tmp)
    if not path:
        raise RuntimeError("no trailer")
    total = max(1, int(round(dur * fps)))
    shots = s["shots"]
    fixed = sum(x[2] for x in shots if len(x) > 2 and x[2])
    free = max(0.1, dur - fixed) / max(1, sum(len(x) < 3 or not x[2] for x in shots))
    edges, acc = [0], 0.0
    for x in shots:
        acc += x[2] if len(x) > 2 and x[2] else free
        edges.append(min(total, round(acc * fps)))
    edges[-1] = total
    fr = None
    for shot, a, b in zip(shots, edges, edges[1:]):
        st, pos, extra = shot[0], shot[1], shot[3:]
        src = directed_frames(path, st, (b - a) / fps + 0.2, fps, pos, s.get("grade"), extra[0] if extra else 1.0)
        for k in range(a, b):
            fr = next(src, fr)
            if fr is None:
                raise RuntimeError(f"no picture at {st}")
            z = 1.0 + 0.06 * (1 - ease((k - a) / fps / 0.2))
            im = fr
            if z > 1.001:
                w2, h2 = int(W * z), int(H * z)
                x, y = (w2 - W) // 2, (h2 - H) // 2
                im = fr.resize((w2, h2), Image.BILINEAR).crop((x, y, x + W, y + H))
            enc_stdin.write(directed_overlay(im, s, k / fps, handle).tobytes())
        src.close()

def join_intro_sound(trailer, intro, voice_file, tmp):
    """Trailer clips (original sound), then the voiceover, each brought to the same loudness."""
    out = os.path.join(tmp, "voice_with_intro.wav")
    cmd, fx, n = ["ffmpeg", "-y", "-loglevel", "error"], "", len(intro)
    for i, (st, dur) in enumerate(intro):
        cmd += ["-ss", f"{st:.3f}", "-t", f"{dur:.4f}", "-i", trailer]
        fx += (f"[{i}:a]aresample=44100,aformat=channel_layouts=stereo,afade=t=in:d=0.015,"
               f"afade=t=out:st={dur - 0.05:.3f}:d=0.05,apad,atrim=0:{dur:.4f}[c{i}];")
    fx += "".join(f"[c{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100[a];"
    fx += f"[{n}:a]aresample=44100,aformat=channel_layouts=stereo,loudnorm=I=-15:TP=-1.5:LRA=11,aresample=44100[v];[a][v]concat=n=2:v=0:a=1[o]"
    subprocess.run(cmd + ["-i", voice_file, "-filter_complex", fx, "-map", "[o]", out], check=True)
    return out

def directed_spec(appid, handle, cache_dir, tmp):
    """(spec, facts, caption) from data/directed/<appid>.json, or None when there is no plan or no voice."""
    p = os.path.join(HERE, "data", "directed", f"{appid}.json")
    if not os.path.exists(p):
        return None
    plan = json.load(open(p))
    f = game_facts(appid)
    on_sale = bool(f.get("discount"))
    fill = {"pct": str(f["pct"]), "reviews": f"{f['reviews']:,}", "developer": f["developer"],
            "sale": f"{f['discount']}% off on Steam right now: {f['final']} in the US.\n\n" if on_sale else ""}
    def put(t):
        for a, b in fill.items():
            t = t.replace("{" + a + "}", b)
        return t
    parts = [put(l["say"]) for l in plan["lines"]]
    got = voice.speak(" ".join(parts), cache_dir)
    if not got:
        return None
    audio, al = got
    ws = voice.words_of(al)
    fps = 30
    starts = voice.part_starts(parts, ws) + [ws[-1][2] + 0.6]
    cuts = [round(x * fps) for x in starts]
    scenes, last = [], None
    sale_pill = f"{f['discount']}% OFF  ·  {f['final']} ON STEAM" if on_sale and plan.get("sale_badge", True) else None
    intro = []
    for c in plan.get("intro") or []:       # short trailer clips with their own sound, before the voice starts
        n = round((c["to"] - c["from"]) * fps) / fps
        intro.append((c["from"], n))
        scenes.append({"appid": appid, "grade": plan.get("grade"), "dur": n, "shots": c["shots"], "label": c["label"], "label_color": c.get("color"),
                       "pill": sale_pill, "captions": [[tuple(w) for w in g] for g in c.get("captions", [])], "big": c["label"], "sub": "", "kicker": ""})
    for i, l in enumerate(plan["lines"]):
        a, b = cuts[i] / fps, cuts[i + 1] / fps
        mine = [(w, x - a, y - a) for w, x, y in ws if a - 0.01 <= x < b - 0.01]
        pill = l.get("pill")
        if i == 0 and sale_pill:      # only while the game is discounted
            pill = sale_pill
        if pill and "{pct}" in pill and f["pct"] is None:
            pill = None
        scenes.append({"appid": appid, "grade": plan.get("grade"), "dur": b - a, "cap_y": l.get("cap_y"), "shots": l["shots"], "headline": l.get("headline"), "title": l.get("title"),
                       "title_on": bool(l.get("title")) and l.get("title") == last, "pill": put(pill) if pill else None,
                       "captions": voice.chunks(mine), "big": l.get("headline") or l.get("title") or "", "sub": "", "kicker": ""})
        last = l.get("title")
        print(f"line {i}: {a:.2f}-{b:.2f}s  {parts[i]}")
    mp3 = os.path.join(tmp, "voice.mp3")
    open(mp3, "wb").write(audio)
    if intro:
        mp3 = join_intro_sound(get_trailer(appid, tmp), intro, mp3, tmp)
    f.update(ai_voice=True, script=parts)
    return {"handle": handle, "fps": fps, "scenes": scenes, "voice": mp3}, f, put(plan["caption"])

def render_footage_scene(s, first, handle, dur, fps, enc_stdin, tmp):
    appid = int(s["appid"])
    path = get_trailer(appid, tmp)
    if not path:
        raise RuntimeError("no trailer")
    if appid not in _WINDOWS:
        _WINDOWS[appid] = motion_windows(path)
    total = max(1, int(round(dur * fps)))
    cuts = max(1, math.ceil(dur / CUT))
    starts = next_windows(appid, cuts)
    k = 0
    for ci, st in enumerate(starts):
        n_cut = min(int(round(CUT * fps)), total - k)
        j = 0
        for fr in footage_frames(path, st, n_cut / fps + 0.1, fps):
            if j >= n_cut:
                break
            tc = j / fps
            z = 1.0 + 0.07 * (1 - ease(tc / 0.25))      # punch-in at each cut
            if z > 1.001:
                w2, h2 = int(W * z), int(H * z)
                fr = fr.resize((w2, h2), Image.BILINEAR).crop(((w2 - W) // 2, (h2 - H) // 2, (w2 - W) // 2 + W, (h2 - H) // 2 + H))
            enc_stdin.write(footage_overlay(fr, s, k / fps + (0.3 if first else 0.0), first, handle).tobytes())
            j += 1
            k += 1
        while j < n_cut:          # trailer ran short: hold the last frame
            enc_stdin.write(footage_overlay(fr, s, k / fps, first, handle).tobytes())
            j += 1
            k += 1

# ---------- one-game template: spec file holds just the Steam app id (or {"template":"single","appid":N}) ----------
HOOKS = [
    "YOUR FRIENDS HAVEN'T FOUND THIS YET",
    "PLAY THIS WITH YOUR BEST FRIEND",
    "A CO-OP GEM MOST PLAYERS MISSED",
    "SAVE THIS FOR GAME NIGHT",
]

# Neutral hooks for games that already have an audience: never call those "missed" or "hidden".
HOOKS_KNOWN = [
    "PLAY THIS WITH YOUR BEST FRIEND",
    "SAVE THIS FOR GAME NIGHT",
    "YOUR NEXT CO-OP NIGHT, SORTED",
]
HIDDEN_MAX_REVIEWS = 1000

def _get_json(url):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    for k in range(4):
        try:
            r = json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace"))
            if r:
                return r
            why = "empty answer"
        except Exception as e:
            why = e
        print(f"retry {k + 1}: {url.split('?')[0]} ({why})")
        time.sleep(5 * (k + 1))
    raise RuntimeError(f"no answer from {url.split('?')[0]}: {why}")

def game_facts(appid):
    d = (_get_json(f"https://store.steampowered.com/api/appdetails?appids={appid}&cc=us&l=english").get(str(appid)) or {}).get("data") or {}
    pos = neg = 0
    try:
        q = _get_json(f"https://store.steampowered.com/appreviews/{appid}?json=1&language=all&purchase_type=all&num_per_page=0&filter=all").get("query_summary") or {}
        pos, neg = int(q.get("total_positive") or 0), int(q.get("total_negative") or 0)
        print("steam reviews:", pos, neg)
    except Exception as e:
        print("steam reviews failed:", e)
    if pos + neg == 0:
        try:
            sp = _get_json(f"https://steamspy.com/api.php?request=appdetails&appid={appid}")
            pos, neg = int(sp.get("positive") or 0), int(sp.get("negative") or 0)
            print("steamspy reviews:", pos, neg)
        except Exception as e:
            print("steamspy failed:", e)
    if pos + neg == 0:                 # last resort: numbers saved when the game was picked
        try:
            g = json.load(open(os.path.join(HERE, "data", "ratings.json")))[str(appid)]
            pos = round(g["positive_pct"] * g["reviews"]); neg = g["reviews"] - pos
            print("using numbers saved at pick time:", pos, neg)
        except Exception as e:
            print("no saved numbers:", e)
    n = pos + neg
    pct = min(round(100 * pos / n), 99 if pos < n else 100) if n else None
    cats = {c.get("id") for c in d.get("categories") or []}
    online, local = bool(cats & {38}), bool(cats & {39, 24})
    coop = "ONLINE + LOCAL CO-OP" if online and local else "ONLINE CO-OP" if online else "LOCAL CO-OP" if local else "CO-OP"
    po = d.get("price_overview") or {}
    price = "FREE" if d.get("is_free") else (po.get("final_formatted") or "")
    if po.get("discount_percent"):
        price += f" (-{po['discount_percent']}%)"
    return dict(discount=int(po.get("discount_percent") or 0), final=po.get("final_formatted") or "", genres=[g.get("description") for g in d.get("genres") or []], name=d.get("name", f"App {appid}"), developer=", ".join(d.get("developers") or []),
                pct=pct, reviews=n, coop=coop, price=price)

def single_spec(appid, handle):
    f = game_facts(appid)
    name = f["name"].upper().replace('"', "")
    rating = f"{f['pct']}% POSITIVE" if f["pct"] is not None else ""
    revs = f"{f['reviews']:,} REVIEWS" if f["reviews"] else ""
    pool = HOOKS if 0 < f["reviews"] < HIDDEN_MAX_REVIEWS else HOOKS_KNOWN
    hook = pool[appid % len(pool)]
    scenes = [
        {"dur": 2.2, "appid": appid, "kicker": "  ·  ".join(x for x in (rating, revs) if x), "big": hook},
        {"dur": 4.5, "appid": appid, "kicker": "", "big": name, "sub": rating, "tag": revs},
        {"dur": 4.0, "appid": appid, "kicker": "", "big": f["coop"], "sub": f["price"], "tag": "ON STEAM"},
        {"dur": 2.5, "appid": appid, "kicker": "", "big": "TAG YOUR CO-OP PARTNER", "sub": "FOLLOW FOR MORE CO-OP GAMES"},
    ]
    return {"handle": handle, "fps": 30, "scenes": scenes}, f, hook

def add_voice(spec, f, hook, appid, cache_dir, tmp):
    """Re-time the four scenes to the voiceover and attach captions. Leaves spec alone if there is no voice."""
    parts = voice.script_for(appid, f, hook)
    got = voice.speak(" ".join(parts), cache_dir)
    if not got:
        return False
    audio, al = got
    ws = voice.words_of(al)
    starts = voice.part_starts(parts, ws) + [ws[-1][2] + 0.7]
    fps = spec["fps"]
    cuts = [round(x * fps) for x in starts]
    sc = spec["scenes"]
    rating, revs = sc[1]["sub"], sc[1]["tag"]
    sc[0]["big"] = parts[0].strip().rstrip(".").upper()
    sc[1].update(sub=f["price"], tag="ON STEAM")
    sc[2].update(sub=rating, tag=revs)
    sc[3]["big"] = parts[3].strip().rstrip(".").upper()
    for i, s in enumerate(sc):
        a, b = cuts[i] / fps, cuts[i + 1] / fps
        s["dur"] = max(0.5, b - a)
        if i in (1, 2):                 # first and last scene already show the spoken line as the headline
            mine = [(w, x - a, y - a) for w, x, y in ws if a - 0.01 <= x < b - 0.01]
            s["captions"] = voice.chunks(mine)
    mp3 = os.path.join(tmp, "voice.mp3")
    open(mp3, "wb").write(audio)
    spec["voice"] = mp3
    f["ai_voice"] = True
    f["script"] = parts
    return True

def single_caption(f):
    lines = []
    hidden = 0 < f["reviews"] < HIDDEN_MAX_REVIEWS
    if f["pct"] is not None and f["reviews"]:
        tail = ", and it's still flying under the radar." if hidden else "."
        lines.append(f"{f['name']} sits at {f['pct']}% positive from {f['reviews']:,} Steam reviews{tail}")
    else:
        lines.append(f"{f['name']} is a co-op game on Steam.")
    detail = f["coop"].lower().replace("co-op", "co-op").capitalize()
    lines.append(f"{detail}." + (f" {f['price']} on Steam right now (US price when this was made)." if f["price"] else ""))
    lines.append("Tag the friend you'd play this with.")
    if f["developer"]:
        lines.append(f"Footage: official trailer by {f['developer']}, used with permission.")
    if f.get("ai_voice"):
        lines.append("Voiceover: AI-generated.")
    lines.append("#coopgames #indiegames #steamgames" + (" #hiddengems" if hidden else ""))
    return "\n\n".join(lines) + "\n"

def main(spec_path, out):
    spec = json.load(open(spec_path))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp = tempfile.mkdtemp()
    if isinstance(spec, (int, float, str)) or (isinstance(spec, dict) and spec.get("template") == "single"):
        appid = int(spec["appid"] if isinstance(spec, dict) else spec)
        cache = os.path.join(os.path.dirname(os.path.abspath(out)), "voice")
        directed = directed_spec(appid, "@hidden_gamevault", cache, tmp)
        if directed:
            spec, facts, text = directed
        else:
            spec, facts, hook = single_spec(appid, "@hidden_gamevault")
            add_voice(spec, facts, hook, appid, cache, tmp)
            text = single_caption(facts)
        cap = os.path.splitext(out)[0] + ".caption.txt"
        open(cap, "w").write(text)
        json.dump(facts, open(os.path.splitext(out)[0] + ".facts.json", "w"), indent=1)
        print("wrote", cap)
    fps = spec.get("fps", 30)
    handle = spec.get("handle", "")
    style = spec.get("style", "type")   # "type" = typewriter, "pop" = word pop-in with count-up
    files = []
    n = len(spec["scenes"])
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    T0 = 0.0
    for i, s in enumerate(spec["scenes"]):
        gl = gauge_layout(s, probe, i == 0)
        gauge = None
        if gl:
            words, tag, gauge = gl
            lines = type_lines(words, tag)
            if i == 0:
                # hook: the gauge is filling on frame 0, the text types in around it
                gauge["t0"] = 0.0
                for ln in lines:
                    ln["t0"] += 0.35
                if tag:
                    tag["t0"] += 0.35
            else:
                end = (lines[-1]["t0"] + len(lines[-1]["text"]) / CPS) if lines else 0.0
                gauge["t0"] = end + 0.05
                if tag:
                    tag["t0"] = gauge["t0"] + 0.75
        else:
            words, tag = layout(s, probe, first=(i == 0))
            lines = type_lines(words, tag) if style == "type" else None
        part = os.path.join(tmp, f"p{i}.tmp.mp4")
        dur = float(s["dur"])
        frames = max(1, int(round(dur * fps)))
        enc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
                                "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                                "-r", str(fps), part], stdin=subprocess.PIPE)
        done = False
        if s.get("appid"):
            try:
                if s.get("shots"):
                    render_directed_scene(s, handle, dur, fps, enc.stdin, tmp)
                else:
                    render_footage_scene(s, i == 0, handle, dur, fps, enc.stdin, tmp)
                done = True
            except Exception as e:
                print(f"scene {i}: footage unavailable ({e}), using a graphic card", file=sys.stderr)
                if enc.poll() is None:
                    enc.stdin.close(); enc.wait()
                enc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                        "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
                                        "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                                        "-r", str(fps), part], stdin=subprocess.PIPE)
        if not done:
            for k in range(frames):
                enc.stdin.write(draw_frame(s, words, tag, i, n, handle, k / fps, dur, i == 0, lines, gauge, T0).tobytes())
        enc.stdin.close()
        if enc.wait() != 0:
            raise RuntimeError("ffmpeg failed on scene %d" % i)
        T0 += dur
        final = part.replace(".tmp.mp4", ".mp4")
        os.rename(part, final)
        files.append(final)
    lst = os.path.join(tmp, "list.txt")
    open(lst, "w").write("".join(f"file '{p}'\n" for p in files))
    tmp_out = out + ".tmp.mp4"
    # Instagram API wants: moov atom first (faststart), no edit list, AAC audio. Silent track when there is no voice.
    if spec.get("voice"):
        audio_in = ["-i", spec["voice"]]
        audio_fx = ["-af", "loudnorm=I=-15:TP=-1.5:LRA=11,aresample=44100,apad", "-ac", "2"]
    else:
        audio_in = ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
        audio_fx = []
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst] + audio_in +
                   ["-map", "0:v", "-map", "1:a", "-c:v", "copy"] + audio_fx + ["-c:a", "aac", "-b:a", "128k", "-shortest",
                    "-movflags", "+faststart", "-use_editlist", "0", tmp_out], check=True)
    os.rename(tmp_out, out)
    print("wrote", out)

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
