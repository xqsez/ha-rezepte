"""Rezept-App: Weboberfläche, gemeinsamer Speicher und Abgleich mit einer To-do-Liste."""
import base64, datetime, json, math, os, re, secrets, signal, sys, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR", "/data")
MOVE = os.path.join(os.environ.get("SHARE_DIR", "/share"), "rezepte-umzug.json")
CORE = os.environ.get("CORE_API", "http://supervisor/core/api")
ALLOW = os.environ.get("ALLOW_IP", "172.30.32.2")  # nur der Ingress von Home Assistant
PORT = int(os.environ.get("PORT", "8099"))
FILE, PHOTOS = os.path.join(DATA, "rezepte.json"), os.path.join(DATA, "photos")
GROUPS = ("meals", "who", "haupt", "art", "extra", "dep")
VERSION = "1.5.0"
LOCK, WAKE = threading.RLock(), threading.Event()
SYNC = {"ok": None, "msg": "Abgleich startet"}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------- Mengen (gleiche Regeln wie in index.html) ----------
U = {"kg": "kg", "g": "g", "l": "l", "ml": "ml", "el": "EL", "tl": "TL", "dose": "Dose", "dosen": "Dose",
     "packung": "Packung", "packungen": "Packung", "pck": "Packung", "bund": "Bund", "prise": "Prise",
     "prisen": "Prise", "zehe": "Zehe", "zehen": "Zehe", "scheibe": "Scheibe", "scheiben": "Scheibe",
     "becher": "Becher", "glas": "Glas", "gläser": "Glas", "stück": "", "stk": ""}
PL = {"Dose": "Dosen", "Packung": "Packungen", "Prise": "Prisen", "Zehe": "Zehen", "Scheibe": "Scheiben", "Glas": "Gläser"}
_us = "|".join(sorted(U, key=len, reverse=True))
_nu = r"([0-9]+/[0-9]+|[0-9]+(?:[.,][0-9]+)?|[½¼¾])"
R1 = re.compile("^" + _nu + r"\s*(?:(" + _us + r")\.?\s+)?\s*(.+)$", re.I)
R2 = re.compile(r"^(.+?)\s+" + _nu + r"\s*(" + _us + r")?\.?$", re.I)


def num(s):
    if s in "½¼¾":
        return {"½": .5, "¼": .25, "¾": .75}[s]
    if "/" in s:
        a, b = s.split("/")
        return int(a) / int(b) if int(b) else None
    return float(s.replace(",", "."))


def parse(s):
    s = " ".join(s.split())
    q, u, n = None, "", s
    m = R1.match(s)
    if m:
        q, u, n = num(m[1]), m[2], m[3]
    else:
        m = R2.match(s)
        if m:
            n, q, u = m[1], num(m[2]), m[3]
    u = U[u.lower()] if u else ""
    if q is not None and u in ("kg", "l"):
        q, u = q * 1000, {"kg": "g", "l": "ml"}[u]
    return {"q": q, "u": u, "n": n.strip()}


def text(i):
    q, u = i["q"], i["u"]
    if q is None:
        return i["n"]
    if u in ("g", "ml"):
        if q >= 1000:
            q, u = q / 1000, {"g": "kg", "ml": "l"}[u]
        else:
            q = math.floor(q + .5)
    q = math.floor(q * 100 + .5) / 100
    s = ("%.2f" % q).rstrip("0").rstrip(".").replace(".", ",")
    return " ".join(x for x in (s, PL.get(u, u) if q > 1 else u, i["n"]) if x)


def key(n):
    n = n.lower().strip()
    return "eier" if n == "ei" else n[:-1] if re.search(r"(en|eln|ern)$", n) else n


# ---------- Speicher ----------
def fresh():
    return {**load(os.path.join(HERE, "seed.json")), "rev": 1, "items": {}, "learn": {}, "plan": {}, "link": {}, "tomb": [], "list": ""}


def open_db():
    os.makedirs(PHOTOS, exist_ok=True)
    for p in (FILE, FILE + ".bak"):
        if os.path.exists(p):
            try:
                return load(p)
            except ValueError:
                log("Datei beschädigt:", p)
                os.replace(p, f"{p}.defekt-{int(time.time())}")
    return fresh()


def save(visible=True):
    if visible:
        D["rev"] += 1
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(D, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    if os.path.exists(FILE):
        os.replace(FILE, FILE + ".bak")
    os.replace(tmp, FILE)


def state():
    return {k: D[k] for k in ("rev", "rec", "items", "learn", "cats", "plan")} | {"sync": SYNC, "v": VERSION}


def st(v, n):
    if not isinstance(v, str):
        raise ValueError("Text erwartet")
    return v.strip()[:n]


def sl(v, n, count):
    if not isinstance(v, list):
        raise ValueError("Liste erwartet")
    return [x for x in (st(x, n) for x in v[:count]) if x]


def whole(v, lo, hi):
    return max(lo, min(hi, int(v)))


def stamp():
    """Zeitpunkt des Hinzufügens in ms, auch bei mehreren auf einmal eindeutig."""
    return max([int(time.time() * 1000)] + [r.get("add", 0) + 1 for r in D["rec"].values()])


def clean_nutri(v):
    """Nährwerte pro Portion; fehlende Werte bleiben leer."""
    out = {}
    for k in ("kcal", "p", "k", "f"):
        x = (v or {}).get(k)
        if x is not None:
            x = float(x)
            if not 0 <= x <= 20000:
                raise ValueError("Nährwert ungültig")
            x = round(x, 1)
            out[k] = int(x) if x == int(x) else x
    return out


def clean_rec(i, r):
    out = {"id": i, "name": st(r["name"], 120), "meals": sl(r["meals"], 40, 40), "who": sl(r["who"], 40, 40),
           "tags": sl(r["tags"], 40, 200), "time": whole(r["time"], 1, 1440), "por": whole(r["por"], 1, 50),
           "ing": sl(r["ing"], 200, 200), "steps": sl(r["steps"], 3000, 100), "fav": bool(r.get("fav")),
           "nutri": clean_nutri(r.get("nutri")),
           "photo": st(r.get("photo") or "", 60), "sample": bool(r.get("sample")),
           "c": [c for c in r.get("c") or [] if re.fullmatch(r"#[0-9a-fA-F]{3,6}", str(c))][:3]}
    if len(out["c"]) < 3:
        out["c"] = ["#d8432b", "#f4c21f", "#5aa34a"]
    if out["photo"] and not re.fullmatch(r"[0-9a-f]{24}\.jpg", out["photo"]):
        raise ValueError("Foto ungültig")
    if not out["name"]:
        raise ValueError("Name fehlt")
    if isinstance(r.get("add"), int) and 0 < r["add"] < 2 ** 50:
        out["add"] = r["add"]
    return out


def clean_item(i, r):
    q = r["q"]
    if q is not None and not (isinstance(q, (int, float)) and math.isfinite(q) and 0 <= q < 1e9):
        raise ValueError("Menge ungültig")
    n = " ".join(st(r["n"], 200).split())
    if not n:
        raise ValueError("Name fehlt")
    return {"id": i, "q": q, "u": st(r["u"], 20), "n": n, "d": st(r["d"], 40) if r.get("d") else None, "done": bool(r["done"]),
            "src": [{"id": st(s["id"], 80), "name": st(s["name"], 120)} for s in r["src"][:50]]}


def clean_plan(i, r):
    return {"id": i, "day": datetime.date.fromisoformat(r["day"]).isoformat(), "rec": st(r["rec"], 80), "meal": st(r["meal"], 40),
            "who": sl(r["who"], 40, 40), "por": whole(r["por"], 1, 50), "put": bool(r.get("put"))}


def clean_cat(g, l):
    out, seen = [], set()
    for c in l[:200]:
        i, n = st(c["id"], 40), st(c["name"], 60)
        if i and n and i not in seen:
            seen.add(i)
            out.append({"id": i, "name": n})
    if g == "dep" and "d12" not in seen or g == "meals" and not out:
        raise ValueError("Pflichtkategorie fehlt")
    return out


def apply(d):
    """Übernimmt nur geänderte Einträge; None löscht."""
    todo = []
    for sec in ("rec", "items", "learn", "cats", "plan"):
        for k, v in (d.get(sec) or {}).items():
            if not re.fullmatch(r"[^\x00-\x1f]{1,200}", k) or k == "__proto__":
                raise ValueError("Schlüssel ungültig")
            if sec == "cats" and (k not in GROUPS or v is None):
                raise ValueError("Kategorie ungültig")
            if v is not None:
                v = {"rec": clean_rec, "items": clean_item, "cats": clean_cat, "plan": clean_plan, "learn": lambda k, v: st(v, 40)}[sec](k, v)
            todo.append((sec, k, v))
    for sec, k, v in todo:
        if v is None:
            D[sec].pop(k, None)
            if sec == "items" and k in D["link"]:
                D["tomb"].append(D["link"].pop(k)["uid"])
        else:
            if sec == "rec":
                v["add"] = (D["rec"].get(k) or {}).get("add") or v.get("add") or stamp()
            D[sec][k] = v
    if todo:
        save()
        WAKE.set()


# ---------- Rezepte von außen (stdin) ----------
TAGS = ("haupt", "art", "extra")
NUTRI = {"kcal": "kcal", "protein": "p", "kohlenhydrate": "k", "fett": "f"}


def cat_id(groups, n):
    return next((c["id"] for g in groups for c in D["cats"][g] if c["name"].lower() == n.lower()), None)


def meal_ids(names):
    out = []
    for n in names or []:
        i = cat_id(["meals"], {"mittagessen": "Mittag", "abend": "Abendessen", "snack": "Snacks", "getränk": "Getränke"}.get(n.lower(), n))
        if not i:
            raise ValueError("Unbekannte Mahlzeit: " + n)
        out.append(i)
    return out


def get(groups, n, into):
    """Kennung einer Kategorie oder Person; Unbekanntes wird angelegt."""
    i = cat_id(groups, n[:60])
    if not i:
        i = "c" + secrets.token_hex(5)
        D["cats"][into].append({"id": i, "name": n[:60]})
    return i


def by_name(n):
    n = str(n).strip().lower()
    return next((x for x in D["rec"].values() if x["name"].lower() == n), None)


def take(r):
    with LOCK:
        meals = meal_ids(r.get("mahlzeiten"))
        if not meals or not r.get("zutaten"):
            raise ValueError("mahlzeiten und zutaten sind nötig")
        old = by_name(r["name"])
        i = old["id"] if old else "r" + secrets.token_hex(6)
        nw = r.get("naehrwerte")
        nutri = {"kcal": nw.get("kcal"), "p": nw.get("protein"), "k": nw.get("kohlenhydrate"), "f": nw.get("fett")} if nw else (old or {}).get("nutri")
        rec = clean_rec(i, {"nutri": nutri, "name": r["name"], "meals": meals, "who": [], "tags": [], "time": r.get("zeit") or 30,
                            "por": r.get("portionen") or 2, "ing": r["zutaten"], "steps": r.get("schritte") or [],
                            "fav": bool(r.get("favorit")) or bool(old and old["fav"]), "photo": old["photo"] if old else "",
                            "c": old["c"] if old else secrets.choice([["#d8432b", "#f4c21f", "#5aa34a"], ["#e79a3c", "#fff3cf", "#a5301c"], ["#7aa83c", "#f2c65a", "#d8432b"]])})
        rec["who"] = [get(["who"], n, "who") for n in sl(r.get("personen") or [], 60, 20)]
        for n in sl(r.get("kategorien") or [], 60, 50):
            if n.lower() == "favorit":
                rec["fav"] = True
            else:
                rec["tags"].append(get(TAGS, n, "extra"))
        rec["add"] = (old or {}).get("add") or stamp()
        D["rec"][i] = rec
        save()
        log("Rezept aktualisiert:" if old else "Rezept gespeichert:", rec["name"])


EDIT = {"rezept", "name", "mahlzeiten", "personen", "kategorien", "zeit", "portionen", "zutaten", "schritte", "naehrwerte", "favorit"}


def edit(e):
    """Ändert nur die genannten Felder; Foto, Wochenplan und alles andere bleiben."""
    with LOCK:
        if set(e) - EDIT:
            raise ValueError("Unbekannte Felder: " + ", ".join(sorted(set(e) - EDIT)))
        old = by_name(e["rezept"])
        if not old:
            raise ValueError("Kein Rezept mit dem Namen: " + str(e["rezept"]))
        if len(e) < 2:
            raise ValueError("Keine Änderung angegeben")
        rec = dict(old)
        for a, b in (("name", "name"), ("zeit", "time"), ("portionen", "por"), ("zutaten", "ing"), ("schritte", "steps")):
            if a in e:
                rec[b] = e[a]
        if "favorit" in e:
            if not isinstance(e["favorit"], bool):
                raise ValueError("favorit muss true oder false sein")
            rec["fav"] = e["favorit"]
        if "mahlzeiten" in e:
            rec["meals"] = meal_ids(e["mahlzeiten"])
        if "naehrwerte" in e:
            if set(e["naehrwerte"]) - set(NUTRI):
                raise ValueError("Unbekannte Nährwerte")
            rec["nutri"] = {**(old.get("nutri") or {}), **{NUTRI[k]: v for k, v in e["naehrwerte"].items()}}
        who = sl(e["personen"], 60, 20) if "personen" in e else None
        tags = sl(e["kategorien"], 60, 50) if "kategorien" in e else None
        rec = clean_rec(old["id"], rec)
        if not rec["meals"] or not rec["ing"]:
            raise ValueError("mahlzeiten und zutaten dürfen nicht leer sein")
        same = by_name(rec["name"])
        if same and same["id"] != old["id"]:
            raise ValueError("Name schon vergeben: " + rec["name"])
        if who is not None:  # erst nach allen Prüfungen, damit Abgelehntes nichts anlegt
            rec["who"] = [get(["who"], n, "who") for n in who]
        if tags is not None:
            rec["tags"] = [get(TAGS, n, "extra") for n in tags]
        D["rec"][old["id"]] = rec
        if rec["name"] != old["name"]:  # Herkunft auf der Einkaufsliste mitziehen
            for it in D["items"].values():
                for x in it["src"]:
                    if x["id"] == old["id"]:
                        x["name"] = rec["name"]
        save()
        log("Rezept bearbeitet:", old["name"] + (" -> " + rec["name"] if rec["name"] != old["name"] else ""))


def show(what):
    """Schreibt alle Namen oder einzelne Rezepte ins Protokoll, im selben Format wie beim Eintragen."""
    with LOCK:
        if what == "alle":
            for r in sorted(D["rec"].values(), key=lambda r: r["name"].lower()):
                log("Vorhanden:", r["name"])
            return
        names = {c["id"]: c["name"] for g in GROUPS for c in D["cats"][g]}
        nm = lambda ids: [names[i] for i in ids if i in names]
        for n in [what] if isinstance(what, str) else what:
            r = by_name(n)
            if not r:
                log("Nicht gefunden:", n)
                continue
            nutri = r.get("nutri") or {}
            log("Inhalt:", json.dumps({"name": r["name"], "mahlzeiten": nm(r["meals"]), "personen": nm(r["who"]), "kategorien": nm(r["tags"]),
                                       "zeit": r["time"], "portionen": r["por"], "zutaten": r["ing"], "schritte": r["steps"],
                                       "naehrwerte": {a: nutri[b] for a, b in NUTRI.items() if b in nutri}, "favorit": r["fav"]}, ensure_ascii=False))


KEEP = ("rec", "items", "learn", "cats", "plan", "link", "tomb", "list")


def export():
    with LOCK:
        out = {k: D[k] for k in KEEP}
        out["fotos"] = {}
        for r in D["rec"].values():
            p = os.path.join(PHOTOS, r["photo"])
            if r["photo"] and os.path.exists(p):
                with open(p, "rb") as f:
                    out["fotos"][r["photo"]] = base64.b64encode(f.read()).decode()
        with open(MOVE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
        os.replace(MOVE + ".tmp", MOVE)
        log("Umzug bereitgestellt:", len(out["rec"]), "Rezepte,", len(out["items"]), "Artikel,", len(out["fotos"]), "Fotos")


def restore():
    new = load(MOVE)
    new["plan"] = {i: clean_plan(i, r) for i, r in new.get("plan", {}).items()}
    rec = {i: clean_rec(i, r) for i, r in new["rec"].items()}
    items = {i: clean_item(i, r) for i, r in new["items"].items()}
    cats = {g: clean_cat(g, new["cats"][g]) for g in GROUPS}
    with LOCK:
        for n, b in new["fotos"].items():
            if re.fullmatch(r"[0-9a-f]{24}\.jpg", n):
                with open(os.path.join(PHOTOS, n), "wb") as f:
                    f.write(base64.b64decode(b))
        D.update({k: new[k] for k in KEEP} | {"rec": rec, "items": items, "cats": cats})
        save()
    log("Umzug übernommen:", len(rec), "Rezepte,", len(items), "Artikel,", len(new["fotos"]), "Fotos")


def handle(msg):
    if isinstance(msg, str):
        msg = json.loads(msg)
    if msg.get("umzug") == "export":
        return export()
    if msg.get("umzug") == "import":
        return restore()
    if "lesen" in msg:
        return show(msg["lesen"])
    if "bearbeiten" in msg:
        b = msg["bearbeiten"]
        for e in b if isinstance(b, list) else [b]:
            try:
                edit(e)
            except Exception as x:
                log("Änderung abgelehnt:", repr(x))
        return
    for r in msg.get("rezepte") or [msg["rezept"]]:
        try:
            take(r)
        except Exception as e:
            log("Rezept abgelehnt:", repr(e))


def stdin_loop():
    dec, buf = json.JSONDecoder(), b""
    while True:
        part = os.read(0, 65536)
        if not part:
            return
        buf += part
        while buf.strip():
            try:
                s = buf.decode("utf-8").lstrip()
                msg, end = dec.raw_decode(s)
            except ValueError:
                if b"\n" in buf and buf.endswith(b"\n") or len(buf) > 2_000_000:
                    log("Eingabe war kein gültiges JSON")
                    buf = b""
                break
            buf = s[end:].encode()
            try:
                handle(msg)
            except Exception as e:
                log("Eingabe abgelehnt:", repr(e))


# ---------- Abgleich mit Home Assistant ----------
class Gone(Exception):
    pass


def call(service, entity, response=False, **data):
    req = urllib.request.Request(f"{CORE}/services/todo/{service}" + ("?return_response" if response else ""),
                                 json.dumps({"entity_id": entity, **data}).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + os.environ.get("SUPERVISOR_TOKEN", ""), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.load(r)


def fetch(entity):
    r = (call("get_items", entity, True, status=["needs_action", "completed"]).get("service_response") or {}).get(entity)
    if r is None:
        raise Gone(f"Liste {entity} nicht gefunden")
    return {i["uid"]: i for i in r["items"] if i.get("uid")}


empty = 0


def sync(entity):
    global empty
    with LOCK:
        before = json.dumps([D["items"], D["link"], D["tomb"], D["list"]], sort_keys=True)
        seen = json.dumps(D["items"], sort_keys=True)
        try:
            _sync(entity)
        finally:
            if json.dumps([D["items"], D["link"], D["tomb"], D["list"]], sort_keys=True) != before:
                save(json.dumps(D["items"], sort_keys=True) != seen)


def _sync(entity):
    global empty
    items, link = D["items"], D["link"]
    remote = fetch(entity)
    if D["list"] != entity:  # andere Liste gewählt: neu verknüpfen, nichts löschen
        link.clear()
        D["tomb"].clear()
        D["list"] = entity
    empty = empty + 1 if not remote and len(link) > 2 else 0
    if 0 < empty < 3:  # plötzlich leer: erst bestätigen lassen
        return
    for uid in list(D["tomb"]):
        if uid in remote:
            call("remove_item", entity, item=[uid])
            del remote[uid]
        D["tomb"].remove(uid)
    for i, l in list(link.items()):
        if l["uid"] not in remote:
            del link[i]
            items.pop(i, None)
    isdone = lambda r: r["status"] == "completed"

    def adopt():
        used = {l["uid"] for l in link.values()}
        for i, it in items.items():
            if i not in link:
                r = next((r for u, r in remote.items() if u not in used and r["summary"] == text(it)), None)
                if r:
                    used.add(r["uid"])
                    link[i] = {"uid": r["uid"], "sum": r["summary"], "done": isdone(r)}
        return used
    used = adopt()
    for uid, r in list(remote.items()):
        if uid in used or not r["summary"].strip():
            continue
        p = parse(r["summary"][:200])
        same = None if isdone(r) else next((x for x in items.values() if not x["done"] and key(x["n"]) == key(p["n"])
                                            and x["u"] == p["u"] and (x["q"] is None) == (p["q"] is None)), None)
        if same:
            call("remove_item", entity, item=[uid])
            if p["q"] is not None:
                same["q"] += p["q"]
        else:
            i = "h" + secrets.token_hex(6)
            items[i] = {"id": i, **p, "d": None, "done": isdone(r), "src": []}
            link[i] = {"uid": uid, "sum": r["summary"], "done": isdone(r)}
    new = [it for i, it in items.items() if i not in link]
    for it in new:
        call("add_item", entity, item=text(it))
    if new:
        remote = fetch(entity)
        adopt()
    for i, l in link.items():
        it, r = items[i], remote.get(l["uid"])
        if not r:
            continue
        ch, t = {}, text(it)
        if t != l["sum"]:
            ch["rename"] = l["sum"] = t
        elif r["summary"] != l["sum"]:
            it.update(parse(r["summary"][:200]))
            l["sum"] = r["summary"]
        if it["done"] != l["done"]:
            l["done"] = it["done"]
            ch["status"] = "completed" if it["done"] else "needs_action"
        elif isdone(r) != l["done"]:
            it["done"] = l["done"] = isdone(r)
        if ch:
            call("update_item", entity, item=l["uid"], **ch)


def sync_loop():
    try:
        entity = load(os.path.join(DATA, "options.json"))["liste"]
    except (OSError, ValueError, KeyError):
        entity = "todo.einkaufsliste"
    while True:
        WAKE.clear()
        try:
            sync(entity)
            new = {"ok": True, "msg": ""}
        except Gone as e:
            new = {"ok": False, "msg": str(e)}
        except Exception as e:
            new = {"ok": False, "msg": "Home Assistant antwortet nicht"}
            if SYNC["msg"] != new["msg"]:
                log("Abgleich:", repr(e))
        if new != SYNC:
            with LOCK:
                SYNC.update(new)
            log("Abgleich mit", entity, "läuft" if new["ok"] else "gestört: " + new["msg"])
        WAKE.wait(4 if new["ok"] else 8)


# ---------- Web ----------
class Web(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *a):
        pass

    def send(self, code, body=b"", kind="application/json", cache="no-store"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in {"Content-Type": kind, "Content-Length": len(body), "Cache-Control": cache, "X-Content-Type-Options": "nosniff"}.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def ok_ip(self):
        if ALLOW == "*" or self.client_address[0] == ALLOW:
            return True
        self.close_connection = True
        self.send(403, {"error": "Nur über Home Assistant erreichbar"})

    def do_GET(self):
        if not self.ok_ip():
            return
        path, _, query = self.path.partition("?")
        path = "/" + path.strip("/")
        if path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self.send(200, f.read().replace(b"__VERSION__", VERSION.encode()), "text/html; charset=utf-8")
        if path == "/api/state":
            with LOCK:
                if query == f"rev={D['rev']}":
                    return self.send(200, {"rev": D["rev"], "same": True, "v": VERSION, "sync": dict(SYNC)})
                body = json.dumps(state(), ensure_ascii=False).encode()
            return self.send(200, body)
        m = re.fullmatch(r"/api/photo/([0-9a-f]{24}\.jpg)", path)
        if m and os.path.exists(os.path.join(PHOTOS, m[1])):
            with open(os.path.join(PHOTOS, m[1]), "rb") as f:
                return self.send(200, f.read(), "image/jpeg", "private, max-age=31536000, immutable")
        self.send(404, {"error": "Nicht gefunden"})

    def do_POST(self):
        if not self.ok_ip():
            return
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= 4_000_000:
            self.close_connection = True
            return self.send(413, {"error": "Zu groß oder leer"})
        body, path = self.rfile.read(n), "/" + self.path.strip("/")
        if path == "/api/photo":
            if not body.startswith(b"\xff\xd8\xff"):
                return self.send(400, {"error": "Kein JPG"})
            name = secrets.token_hex(12) + ".jpg"
            with open(os.path.join(PHOTOS, name), "wb") as f:
                f.write(body)
            return self.send(200, {"name": name})
        if path == "/api/apply":
            try:
                with LOCK:
                    apply(json.loads(body))
                    out = json.dumps(state(), ensure_ascii=False).encode()
                return self.send(200, out)
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                return self.send(400, {"error": str(e)})
        self.send(404, {"error": "Nicht gefunden"})


D = open_db()
D.setdefault("plan", {})
for _n, _r in enumerate(D["rec"].values(), 1):  # ältere Bestände: Reihenfolge des Anlegens übernehmen
    _r.setdefault("add", _n)
def stop(*_):
    LOCK.acquire(timeout=5)  # laufendes Speichern abwarten
    log("Rezept-App beendet")
    os._exit(0)


if __name__ == "__main__":
    save(False)
    used = {r["photo"] for r in D["rec"].values()}
    for f in os.listdir(PHOTOS):  # Fotos ohne Rezept, älter als ein Tag
        p = os.path.join(PHOTOS, f)
        if f not in used and time.time() - os.path.getmtime(p) > 86400:
            os.remove(p)
    for t in (sync_loop, stdin_loop):
        threading.Thread(target=t, daemon=True).start()
    threading.Thread(target=ThreadingHTTPServer(("", PORT), Web).serve_forever, daemon=True).start()
    log("Rezept-App bereit,", len(D["rec"]), "Rezepte")
    done = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: done.set())
    done.wait()
    stop()
