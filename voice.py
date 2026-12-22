"""Voiceover for one-game reels: script text, ElevenLabs speech with timings, word list for captions.
Needs the ELEVENLABS_API_KEY environment variable. Without it (or if the call fails) the reel renders silent."""
import base64, hashlib, json, os, re, sys, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
VOICE_ID = os.environ.get("VOICE_ID", "TX3LPaxmHKxFdv7VOQHJ")   # Liam
API = "https://api.elevenlabs.io/v1"
PARTS = ("hook", "what", "proof", "cta")
GENRES = ["RPG", "Strategy", "Simulation", "Racing", "Sports", "Adventure", "Action", "Casual"]


def script_for(appid, f, hook):
    """Four spoken parts. Only states facts that come from Steam."""
    hidden = 0 < f["reviews"] < 1000
    custom = {}
    try:
        custom = json.load(open(os.path.join(HERE, "data", "scripts.json"))).get(str(appid)) or {}
    except (OSError, ValueError):
        pass
    genre = next((g for g in GENRES if g in f.get("genres", [])), "")
    genre = genre if genre == "RPG" else genre.lower()
    where = {"ONLINE + LOCAL CO-OP": "online or on the same couch", "ONLINE CO-OP": "online with friends",
             "LOCAL CO-OP": "on the same couch"}.get(f["coop"], "with friends")
    kind = f"co-op {genre} game" if genre else "co-op game"
    if f["pct"] is None:
        proof = "It's on Steam right now."
    elif hidden:
        proof = "It's {pct}% positive on Steam, with only {reviews} reviews."
    else:
        proof = "It's {pct}% positive on Steam, from {reviews} reviews."
    auto = {"hook": hook.capitalize().replace("co-op", "co-op") + ".",
            "what": "This is {name}, a " + kind + " you can play " + where + ".",
            "proof": proof, "cta": "Tag your co-op partner."}
    needs_rating = any("{pct}" in str(v) for v in custom.values()) and f["pct"] is None
    src = auto if needs_rating or not all(custom.get(k) for k in PARTS) else custom
    if src is custom and not hidden and "only {reviews}" in custom["proof"]:
        src = dict(custom, proof=auto["proof"])     # the game got popular since the script was written
    name = re.sub(r"[™®©]", "", f["name"]).strip()
    if len(re.sub(r"[^A-Za-z]", "", name)) > 3 and name.isupper():
        name = name.title()                          # all caps can be read out as letters
    name = re.sub(r"\s*\(.*?\)", "", name).rstrip("!?. ")
    fill = {"name": name, "pct": str(f["pct"]), "reviews": f"{f['reviews']:,}"}
    out = []
    for k in PARTS:
        t = src[k]
        for a, b in fill.items():
            t = t.replace("{" + a + "}", b)
        out.append(t)
    return out


def _post(path, body, key):
    req = urllib.request.Request(API + path + "?output_format=mp3_44100_128", data=json.dumps(body).encode(),
                                 headers={"xi-api-key": key, "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=120).read())


def speak(text, cache_dir):
    """Returns (mp3 bytes, alignment dict) or None."""
    path = os.path.join(cache_dir, hashlib.sha256(f"{VOICE_ID}|{text}".encode()).hexdigest()[:16] + ".json")
    if os.path.exists(path):                         # same words, same voice: no new credits
        r = json.load(open(path))
        print("voice: reused saved audio")
        return base64.b64decode(r["audio_base64"]), r["alignment"]
    key = (os.environ.get("ELEVENLABS_API_KEY") or "").strip()
    if not key:
        print("::warning::No ELEVENLABS_API_KEY secret, rendering without a voice")
        return None
    tries = [("/text-to-dialogue/with-timestamps", {"model_id": "eleven_v4", "inputs": [{"text": text, "voice_id": VOICE_ID}]}),
             (f"/text-to-speech/{VOICE_ID}/with-timestamps", {"model_id": "eleven_multilingual_v2", "text": text})]
    for p, body in tries:
        try:
            r = _post(p, body, key)
            al = r.get("alignment") or r.get("normalized_alignment")
            if not r.get("audio_base64") or not al or not al.get("characters"):
                raise ValueError("no audio or timings in the answer")
            os.makedirs(cache_dir, exist_ok=True)
            json.dump({"text": text, "model": body["model_id"], "audio_base64": r["audio_base64"], "alignment": al}, open(path, "w"))
            print(f"voice: {body['model_id']}, {len(text)} characters")
            return base64.b64decode(r["audio_base64"]), al
        except urllib.error.HTTPError as e:
            print(f"::warning::ElevenLabs {body['model_id']} answered {e.code}: {e.read()[:300].decode('utf-8', 'replace')}")
            if e.code == 401:
                return None
        except Exception as e:
            print(f"::warning::ElevenLabs {body['model_id']} failed: {e}")
    return None


def words_of(al):
    """[(word, start, end)] from character timings."""
    out, cur, a, b = [], "", 0.0, 0.0
    for c, s, e in zip(al["characters"], al["character_start_times_seconds"], al["character_end_times_seconds"]):
        if c.isspace():
            if cur:
                out.append((cur, a, b))
            cur = ""
        else:
            if not cur:
                a = s
            cur += c
            b = e
    if cur:
        out.append((cur, a, b))
    return out


def part_starts(parts, words):
    """Second at which each spoken part begins."""
    counts = [len(p.split()) for p in parts]
    scale = len(words) / sum(counts)                 # 1.0 unless the service changed the word count
    idx, n = [], 0
    for c in counts:
        idx.append(min(int(round(n * scale)), len(words) - 1))
        n += c
    return [0.0] + [max(0.0, words[i][1] - 0.06) for i in idx[1:]]


def chunks(words, max_chars=17, max_words=3):
    """Group words into short captions; a new one starts after punctuation."""
    out, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or len(" ".join(x[0] for x in cur)) + 1 + len(w[0]) > max_chars
                    or cur[-1][0][-1] in ".,!?"):
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return out
