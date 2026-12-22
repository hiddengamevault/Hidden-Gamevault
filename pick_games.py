#!/usr/bin/env python3
"""Weekly picker: find N co-op indie hidden gems on Steam, find a contact email,
send each to a Make webhook (one request per game), and remember what was sent.

Env:
  MAKE_HUB_WEBHOOK       Make hub webhook URL (GitHub secret). Each pick is sent as {"kind":"pick", ...}.
  PICK_COUNT             games per week (default 5)
Data files (committed by the workflow):
  data/picked_history.json   app ids already picked (never picked twice)
  data/candidates.json       this week's picks
"""
import datetime, html, json, math, os, re, sys, time, urllib.parse, urllib.request

UA = "Mozilla/5.0 (hidden_gamevault weekly picker; +https://hiddengamevault.github.io/Hidden-Gamevault/)"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
HIST = os.path.join(DATA, "picked_history.json")
OUT = os.path.join(DATA, "candidates.json")

# Filters (tune here)
TAGS = ["Co-op", "Online Co-Op"]
MIN_POSITIVE = 0.90
MIN_REVIEWS, MAX_REVIEWS = 150, 3000
MAX_AGE_YEARS = 4
COOP_CATEGORY_IDS = {9, 38, 39, 48}   # Steam categories: Co-op, Online Co-op, Shared/Split Screen Co-op, LAN Co-op
INDIE_GENRE_ID = "23"
SKIP_EMAIL = re.compile(r"(noreply|no-reply|donotreply|example\.|sentry|wixpress|@2x|\.png|\.jpg|\.gif|\.webp)", re.I)
GOOD_EMAIL = re.compile(r"^(press|pr|media|marketing|business|biz|contact|hello|info|team|partnership|creators?)@", re.I)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def get(url, timeout=25, raw=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read(3_000_000)
    return b if raw else json.loads(b.decode("utf-8", "replace"))


def wilson(pos, n, z=1.96):
    if n == 0:
        return 0.0
    p = pos / n
    return (p + z * z / (2 * n) - z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / (1 + z * z / n)


def steamspy_pool():
    pool = {}
    for tag in TAGS:
        try:
            d = get("https://steamspy.com/api.php?request=tag&tag=" + urllib.parse.quote(tag), timeout=60)
            for k, v in d.items():
                pool[int(k)] = v
            print(f"steamspy tag {tag}: {len(d)} games", file=sys.stderr)
        except Exception as e:
            print("steamspy tag failed", tag, e, file=sys.stderr)
        time.sleep(62)   # SteamSpy allows one list request per minute
    return pool


def steam_search_pool(pages=10):
    """Newest-first Steam store search for co-op indie games, with review counts parsed from the result rows."""
    pool = {}
    row_re = re.compile(r'data-ds-appid="(\d+)".*?<span class="title">(.*?)</span>(.*?)</a>', re.S)
    rev_re = re.compile(r'(\d+)% of the ([\d,]+) user reviews')
    for tags in ("1685,492", "3843,492"):          # Co-op + Indie, Online Co-Op + Indie
        for page in range(pages):
            url = ("https://store.steampowered.com/search/results/?query&start=%d&count=100&sort_by=Released_DESC"
                   "&tags=%s&category1=998&infinite=1&cc=us&l=english" % (page * 100, urllib.parse.quote(tags)))
            try:
                d = get(url)
            except Exception as e:
                print("steam search failed", tags, page, e, file=sys.stderr)
                break
            htm = html.unescape(d.get("results_html") or "")
            n_rows = 0
            for appid, name, rest in row_re.findall(htm):
                n_rows += 1
                m = rev_re.search(rest)
                if not m:
                    continue
                pct, n = int(m.group(1)), int(m.group(2).replace(",", ""))
                pos = round(n * pct / 100)
                pool[int(appid)] = {"name": html.unescape(name), "positive": pos, "negative": n - pos}
            if n_rows == 0:
                break
            time.sleep(1.5)
    print(f"steam search: {len(pool)} co-op indie games with reviews", file=sys.stderr)
    return pool


def prefilter(pool, history):
    out = []
    for appid, v in pool.items():
        if appid in history:
            continue
        pos, neg = int(v.get("positive") or 0), int(v.get("negative") or 0)
        n = pos + neg
        if not (MIN_REVIEWS <= n <= MAX_REVIEWS):
            continue
        if pos / n < MIN_POSITIVE:
            continue
        out.append((wilson(pos, n), appid, v))
    out.sort(reverse=True)
    return out


def parse_date(s):
    for fmt in ("%b %d, %Y", "%d %b, %Y", "%B %d, %Y", "%b %Y", "%Y"):
        try:
            return datetime.datetime.strptime(s.strip(), fmt).date()
        except Exception:
            pass
    return None


def appdetails(appid):
    d = get(f"https://store.steampowered.com/api/appdetails?appids={appid}&cc=us&l=english")
    e = d.get(str(appid)) or {}
    return e.get("data") if e.get("success") else None


def trailer_ok(data):
    for m in data.get("movies") or []:
        if (m.get("mp4") or {}).get("max") or m.get("hls_h264") or m.get("dash_h264"):
            return True
    return False


def find_email(data):
    """Return (email, source). Steam's listed support email first, then the official website."""
    si = data.get("support_info") or {}
    em = (si.get("email") or "").strip()
    if em and "@" in em and not SKIP_EMAIL.search(em):
        return em, "Steam support email"
    site = (data.get("website") or "").strip()
    pages = []
    if site.startswith("http"):
        pages = [site]
        base = site.rstrip("/")
        pages += [base + p for p in ("/press", "/presskit", "/contact")]
    found = []
    for url in pages:
        try:
            txt = html.unescape(get(url, timeout=15, raw=True).decode("utf-8", "replace"))
        except Exception:
            continue
        for e in EMAIL_RE.findall(txt):
            if not SKIP_EMAIL.search(e) and e not in found:
                found.append(e)
        if found:
            best = sorted(found, key=lambda e: (not GOOD_EMAIL.match(e), len(e)))[0]
            return best, "Website " + url
        time.sleep(1)
    if (si.get("url") or "").startswith("http"):
        return "", "Contact form only: " + si["url"]
    return "", "Not found, check " + (site or "Steam page")


def main():
    n_pick = int(os.environ.get("PICK_COUNT", "5"))
    os.makedirs(DATA, exist_ok=True)
    history = set(json.load(open(HIST))) if os.path.exists(HIST) else set()
    pool = steamspy_pool()
    pool.update(steam_search_pool())
    cands = prefilter(pool, history)
    print(f"{len(cands)} pass the review filter", file=sys.stderr)
    today = datetime.date.today()
    picks = []
    for score, appid, v in cands[:80]:
        if len(picks) >= n_pick:
            break
        try:
            data = appdetails(appid)
        except Exception as e:
            print("appdetails failed", appid, e, file=sys.stderr)
            time.sleep(2)
            continue
        time.sleep(1.6)
        if not data or data.get("type") != "game":
            continue
        rd = data.get("release_date") or {}
        if rd.get("coming_soon"):
            continue
        d = parse_date(rd.get("date") or "")
        if d and (today - d).days > MAX_AGE_YEARS * 365:
            continue
        cats = {c.get("id") for c in data.get("categories") or []}
        if not cats & COOP_CATEGORY_IDS:
            continue
        if INDIE_GENRE_ID not in {str(g.get("id")) for g in data.get("genres") or []}:
            continue
        if not trailer_ok(data):
            continue
        email, source = find_email(data)
        pos, neg = int(v.get("positive") or 0), int(v.get("negative") or 0)
        po = data.get("price_overview") or {}
        picks.append({
            "week": today.isoformat(),
            "appid": appid,
            "name": data.get("name", v.get("name", "")),
            "developer": ", ".join(data.get("developers") or []) or v.get("developer", ""),
            "publisher": ", ".join(data.get("publishers") or []) or v.get("publisher", ""),
            "positive_pct": round(pos / (pos + neg), 4),
            "reviews": pos + neg,
            "price": (po.get("final_formatted") or ("Free" if data.get("is_free") else "")),
            "release_date": rd.get("date", ""),
            "steam_url": f"https://store.steampowered.com/app/{appid}/",
            "website": data.get("website") or "",
            "email": email,
            "email_source": source,
        })
        print("picked", appid, data.get("name"), email or "(no email)", file=sys.stderr)

    json.dump({"week": today.isoformat(), "games": picks}, open(OUT, "w"), indent=2)
    json.dump(sorted(history | {p["appid"] for p in picks}), open(HIST, "w"))
    rf = os.path.join(DATA, "ratings.json")      # kept for good: a reply can come weeks after the pick
    ratings = json.load(open(rf)) if os.path.exists(rf) else {}
    ratings.update({str(p["appid"]): {"positive_pct": p["positive_pct"], "reviews": p["reviews"]} for p in picks})
    json.dump(ratings, open(rf, "w"), indent=1)

    hook = (os.environ.get("MAKE_HUB_WEBHOOK") or os.environ.get("MAKE_OUTREACH_WEBHOOK") or "").strip()
    if hook:
        for p in picks:
            body = json.dumps(dict(p, kind="pick")).encode()
            req = urllib.request.Request(hook, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                print("webhook", p["appid"], r.status, file=sys.stderr)
            time.sleep(1)
    else:
        print("MAKE_OUTREACH_WEBHOOK not set: wrote data/candidates.json only", file=sys.stderr)
    print(json.dumps(picks, indent=2))


if __name__ == "__main__":
    main()
