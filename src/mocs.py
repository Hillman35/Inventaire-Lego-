"""MOC : créations de fans, avec photo, notice, liste de pièces et comparaison avec les sets possédés.

Rebrickable donne par son API les MOC faisables avec un seul set, mais pas la liste de pièces d'un MOC :
elle vient d'un fichier exporté sur sa page, au format Rebrickable CSV ou BrickLink XML.
"""
import base64
import binascii
import csv
import io
import json
import logging
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from collections import Counter

import bricklink

API = os.environ.get("INVLEGO_REBRICKABLE_URL", "https://rebrickable.com/api/v3/lego")
PAUSE = 1.1             # Rebrickable accepte environ une demande par seconde
IDEAS_AGE = 30 * 86400
MAX_LINES = 20000
LIMITS = {"pdf": 500 << 20, "photo": 15 << 20}

log = logging.getLogger("inventaire.mocs")

SCHEMA = """
CREATE TABLE IF NOT EXISTS mocs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, designer TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '', img_url TEXT NOT NULL DEFAULT '', num_parts INTEGER NOT NULL DEFAULT 0,
  base_set TEXT NOT NULL DEFAULT '', profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
  built INTEGER NOT NULL DEFAULT 0, photo_at INTEGER NOT NULL DEFAULT 0, pdf_at INTEGER NOT NULL DEFAULT 0, added_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS moc_parts(
  moc_id INTEGER NOT NULL REFERENCES mocs(id) ON DELETE CASCADE, part TEXT NOT NULL, color INTEGER NOT NULL,
  quantity INTEGER NOT NULL, PRIMARY KEY(moc_id, part, color));
CREATE TABLE IF NOT EXISTS loose_parts(
  profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE, part TEXT NOT NULL, color INTEGER NOT NULL,
  quantity INTEGER NOT NULL, PRIMARY KEY(profile_id, part, color));
CREATE TABLE IF NOT EXISTS moc_ideas(set_num TEXT PRIMARY KEY, data TEXT NOT NULL, fetched_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS bricklink_parts(part TEXT PRIMARY KEY, code TEXT NOT NULL);
"""


def plain(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


class MocError(Exception):
    pass


def ask(key, path, **query):
    """Une demande à l'API Rebrickable ; None si la fiche n'existe pas."""
    url = "%s/%s" % (API, path) + ("?" + urllib.parse.urlencode(query, safe=",") if query else "")
    request = urllib.request.Request(url, headers={"Authorization": "key " + key, "User-Agent": "InventaireLego", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=25) as answer:
            return json.loads(answer.read(32 << 20).decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise MocError({401: "Rebrickable refuse cette clé.", 403: "Rebrickable refuse cette clé.",
                        429: "Rebrickable demande de patienter. Réessaie dans quelques minutes."}.get(
                            error.code, "Rebrickable a répondu par une erreur (%d)." % error.code))
    except (OSError, ValueError):
        raise MocError("Rebrickable ne répond pas.")


def about_url(url):
    """Numéro, créateur et nom lus dans l'adresse d'une page MOC de Rebrickable."""
    parts = [urllib.parse.unquote(p) for p in urllib.parse.urlsplit(url).path.split("/") if p]
    if len(parts) < 2 or parts[0] != "mocs" or not re.fullmatch(r"MOC-\d+", parts[1]):
        return "", "", ""
    name = re.sub(r"[-_]+", " ", parts[3]).strip() if len(parts) > 3 else ""
    return parts[1], parts[2] if len(parts) > 2 else "", name[:1].upper() + name[1:]


def read_list(text):
    """{(pièce, couleur Rebrickable): quantité} depuis un CSV Rebrickable ou un XML BrickLink."""
    found = Counter()
    text = text.lstrip("\ufeff").strip()
    try:
        if text.startswith("<"):
            if "<!" in text:
                raise ValueError("XML refusé")
            for item in ElementTree.fromstring(text).iter("ITEM"):
                value = {child.tag: (child.text or "").strip() for child in item}
                if value.get("ITEMTYPE", "P") != "P":
                    raise MocError("Ce fichier contient autre chose que des pièces. Exporte le MOC au format « Rebrickable CSV ».")
                code = int(value.get("COLOR") or 0)
                color = bricklink.FROM_BRICKLINK.get(code, 9999 if code == 0 else None)
                if color is None:
                    raise MocError("La couleur BrickLink %d est inconnue ici. Exporte le MOC au format « Rebrickable CSV »." % code)
                found[(value["ITEMID"], color)] += int(value.get("MINQTY") or value.get("QTY") or 1)
        else:
            first = text.split("\n", 1)[0]
            reader = csv.DictReader(io.StringIO(text), delimiter=max(",;\t", key=first.count))
            names = {re.sub(r"[^a-z]", "", (name or "").lower()): name for name in reader.fieldnames or []}
            part, color, quantity = (next((names[n] for n in options if n in names), None) for options in (
                ("part", "partnum"), ("color", "colorid"), ("quantity", "qty")))
            if not (part and color and quantity):
                raise MocError("Colonnes attendues : Part, Color, Quantity. Choisis « Rebrickable CSV » dans l'export.")
            spare = names.get("isspare")
            for row in reader:
                if row[part] and not (spare and (row[spare] or "").strip().lower() in ("true", "t", "1")):
                    found[(row[part].strip(), int(row[color]))] += int(row[quantity])
    except (ValueError, KeyError, TypeError, AttributeError, ElementTree.ParseError, csv.Error):
        raise MocError("Ce fichier n'est pas une liste de pièces lisible. Choisis « Rebrickable CSV » dans l'export.")
    if not found or len(found) > MAX_LINES or any(q < 1 or q > 100000 or len(p) > 40 for (p, _), q in found.items()):
        raise MocError("Cette liste de pièces est vide ou trop longue.")
    return found


class Mocs:
    def __init__(self, store, setting, pieces):
        self.store = store
        self.setting = setting
        self.pieces = pieces
        self.folder = os.path.join(os.path.dirname(store.path), "mocs")
        self.lock = threading.Lock()
        self.files = threading.Lock()
        self.running = False
        self.progress = (0, 0)
        self.error = ""
        with store.write_lock, store.connect() as db:
            db.executescript(SCHEMA)

    # -- fiches ------------------------------------------------------------
    def row(self, db, moc_id):
        row = db.execute("SELECT * FROM mocs WHERE id=?", (moc_id,)).fetchone()
        if not row:
            raise MocError("Ce MOC est introuvable.")
        return row

    def save(self, fields, moc_id=None):
        with self.store.write_lock, self.store.connect() as db:
            if fields.get("profile_id") and not db.execute("SELECT 1 FROM profiles WHERE id=?", (fields["profile_id"],)).fetchone():
                raise MocError("Profil introuvable.")
            if moc_id is not None:
                self.row(db, moc_id)
                db.execute("UPDATE mocs SET %s WHERE id=?" % ",".join(k + "=?" for k in fields), list(fields.values()) + [moc_id])
                return {"id": moc_id}
            if fields.get("num"):
                same = db.execute("SELECT id FROM mocs WHERE num=?", (fields["num"],)).fetchone()
                if same:
                    raise MocError("Ce MOC est déjà dans ta liste.")
            fields["added_at"] = int(time.time())
            return {"id": db.execute("INSERT INTO mocs(%s) VALUES(%s)" % (",".join(fields), ",".join("?" * len(fields))),
                                     list(fields.values())).lastrowid}

    def delete(self, moc_id):
        with self.files, self.store.write_lock, self.store.connect() as db:
            self.row(db, moc_id)
            db.execute("DELETE FROM mocs WHERE id=?", (moc_id,))
            for kind in LIMITS:
                for end in ("", ".envoi"):
                    try:
                        os.remove(self.path(moc_id, kind) + end)
                    except OSError:
                        pass
        return {"ok": True}

    def import_parts(self, moc_id, text):
        found = read_list(text)
        with self.store.write_lock, self.store.connect() as db:
            self.row(db, moc_id)
            db.execute("DELETE FROM moc_parts WHERE moc_id=?", (moc_id,))
            db.executemany("INSERT INTO moc_parts VALUES(?,?,?,?)", [(moc_id, p, c, q) for (p, c), q in found.items()])
            db.execute("UPDATE mocs SET num_parts=? WHERE id=?", (sum(found.values()), moc_id))
        return {"parts": sum(found.values())}

    # -- photo et notice ---------------------------------------------------
    def path(self, moc_id, kind):
        return os.path.join(self.folder, "%d.%s" % (moc_id, kind))

    def receive(self, moc_id, kind, offset, total, data):
        """Reçoit un fichier par morceaux : DSM limite la taille d'une demande."""
        if kind not in LIMITS or not 0 < total <= LIMITS[kind]:
            raise MocError("Fichier trop volumineux.")
        try:
            data = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise MocError("Envoi illisible.")
        if offset == 0 and not data.startswith((b"%PDF-",) if kind == "pdf" else (b"\xff\xd8", b"\x89PNG", b"RIFF", b"GIF8")):
            raise MocError("Ce fichier n'est pas un PDF." if kind == "pdf" else "Ce fichier n'est pas une photo lisible.")
        with self.files:
            with self.store.connect() as db:
                self.row(db, moc_id)
            os.makedirs(self.folder, exist_ok=True)
            path = self.path(moc_id, kind)
            with open(path + ".envoi", "ab" if offset else "wb") as out:
                if out.tell() != offset or offset + len(data) > total or not data:
                    raise MocError("L'envoi a été interrompu. Recommence.")
                out.write(data)
            if offset + len(data) == total:
                os.replace(path + ".envoi", path)
                with self.store.write_lock, self.store.connect() as db:
                    db.execute("UPDATE mocs SET %s_at=? WHERE id=?" % kind, (int(time.time()), moc_id))
        return {"ok": True}

    # -- comparaison -------------------------------------------------------
    def stock(self, db, profile):
        """Pièces des sets et du vrac d'un profil, ou de tout le monde. Un set incomplet ne compte pas."""
        have = Counter()
        rows = db.execute("SELECT set_num,SUM(quantity) AS n FROM items WHERE state<>'incomplet' AND (?=0 OR profile_id=?) GROUP BY set_num",
                          (profile, profile)).fetchall()
        for row in rows:
            for key, quantity in self.pieces.flat(row["set_num"]).items():
                have[key] += quantity * row["n"]
        for row in db.execute("SELECT part,color,quantity FROM loose_parts WHERE (?=0 OR profile_id=?)", (profile, profile)):
            have[(self.pieces.mold(row["part"]), row["color"])] += row["quantity"]
        return have

    def sets_with(self, part, color, profile):
        """{set: nombre de fois où il contient cette pièce}, pour les mêmes sets que l'inventaire des pièces."""
        if not self.pieces.usable():
            return {}
        with self.store.connect() as db:
            nums = [r["set_num"] for r in db.execute(
                "SELECT DISTINCT set_num FROM items WHERE state<>'incomplet' AND (?=0 OR profile_id=?)", (profile, profile))]
        found = {num: self.pieces.flat(num, False).get((part, color), 0) for num in nums}
        return {num: inside for num, inside in found.items() if inside}

    def inventory(self, query, page, profile, size=96):
        """Pièces issues des sets, ou en vrac si `source` vaut « vrac » : filtrées, triées et découpées en pages."""
        if not self.pieces.usable():
            return {"ready": False}
        have, extra = Counter(), {}
        if query.get("source") == "vrac":
            about = {}
            with self.store.connect() as db:
                for row in db.execute("SELECT * FROM loose_parts WHERE (?=0 OR profile_id=?) ORDER BY profile_id", (profile, profile)):
                    key = row["part"], row["color"]
                    have[key] += row["quantity"]
                    extra.setdefault(key, []).append({"profile_id": row["profile_id"], "quantity": row["quantity"]})
        else:
            with self.store.connect() as db:
                rows = db.execute("SELECT set_num,SUM(CASE WHEN state<>'incomplet' THEN quantity ELSE 0 END) AS n,"
                                  "SUM(state='incomplet') AS broken FROM items WHERE (?=0 OR profile_id=?) GROUP BY set_num ORDER BY set_num",
                                  (profile, profile)).fetchall()
            about = {"sets": 0, "unknown": 0, "incomplete": sum(bool(r["broken"]) for r in rows)}
            for row in rows:
                if row["n"]:
                    content = self.pieces.flat(row["set_num"], False)
                    about["sets" if content else "unknown"] += 1
                    for key, quantity in content.items():
                        have[key] += quantity * row["n"]
                        extra.setdefault(key, []).append(row["set_num"])
        parts = [dict(info, quantity=quantity, **{"owners" if query.get("source") == "vrac" else "sets": extra[key]})
                 for info, (key, quantity) in zip(self.pieces.describe(list(have)), have.items())]
        colors = Counter()
        for part in parts:
            colors[part["color"]] += part["quantity"]
        rank = {color: index for index, (color, _) in enumerate(colors.most_common())}
        words = plain(query.get("q", "")).split()[:8]
        kept = [p for p in parts if (not query.get("color") or p["color"] == query["color"])
                and all(w in plain("%s %s %s" % (p["name"], p["num"], p["color"])) for w in words)]
        first = {"color": lambda p: rank[p["color"]], "name": lambda p: p["name"].casefold()}.get(query.get("sort"), lambda p: 0)
        kept.sort(key=lambda p: (first(p), -p["quantity"], p["name"], p["num"], p["color"]))
        return dict(about, ready=True, total=sum(have.values()), lots=len(have), colors=colors.most_common(),
                    parts=kept[page * size:(page + 1) * size], more=len(kept) > (page + 1) * size)

    # -- pièces en vrac ----------------------------------------------------
    def find_parts(self, text):
        text = text.strip()
        if not self.pieces.usable():
            raise MocError("Les listes de pièces se copient sur le NAS. Réessaie dans une minute ou deux.")
        spaced = re.sub(r"(?<=\d)\s*x\s*(?=\d)", " x ", plain(text))
        return {"parts": self.pieces.search(text, spaced.split()[:8])}

    def part_colors(self, part):
        colors = self.pieces.colors_of(part) if self.pieces.usable() else []
        if not colors:
            raise MocError("Cette pièce est introuvable.")
        return {"colors": colors}

    def put_loose(self, profile, part, color, delta):
        """Ajoute ou retire des pièces en vrac chez un profil."""
        if color not in [c["id"] for c in self.part_colors(part)["colors"]] and delta > 0:
            with self.store.connect() as db:
                if not db.execute("SELECT 1 FROM loose_parts WHERE part=? AND color=?", (part, color)).fetchone():
                    raise MocError("Cette couleur est inconnue pour cette pièce.")
        self.add_loose(profile, {(part, color): delta})
        with self.store.connect() as db:
            return {"owners": [dict(r) for r in db.execute(
                "SELECT profile_id,quantity FROM loose_parts WHERE part=? AND color=? ORDER BY profile_id", (part, color))]}

    def add_loose(self, profile, found):
        with self.store.write_lock, self.store.connect() as db:
            if not db.execute("SELECT 1 FROM profiles WHERE id=?", (profile,)).fetchone():
                raise MocError("Profil introuvable.")
            for (part, color), quantity in found.items():
                row = db.execute("SELECT quantity FROM loose_parts WHERE profile_id=? AND part=? AND color=?", (profile, part, color)).fetchone()
                total = min(1000000, (row["quantity"] if row else 0) + quantity)
                if total > 0:
                    db.execute("INSERT OR REPLACE INTO loose_parts VALUES(?,?,?,?)", (profile, part, color, total))
                else:
                    db.execute("DELETE FROM loose_parts WHERE profile_id=? AND part=? AND color=?", (profile, part, color))
        return {"parts": sum(found.values())}

    def export_loose(self, profile):
        with self.store.connect() as db:
            rows = db.execute("SELECT part,color,SUM(quantity) AS n FROM loose_parts WHERE (?=0 OR profile_id=?) GROUP BY part,color ORDER BY part,color",
                              (profile, profile)).fetchall()
        return "Part,Color,Quantity\r\n" + "".join("%s,%d,%d\r\n" % tuple(r) for r in rows)

    def needs(self, db, moc):
        rows = db.execute("SELECT part,color,quantity FROM moc_parts WHERE moc_id=?", (moc["id"],)).fetchall()
        if rows:
            return {(r["part"], r["color"]): r["quantity"] for r in rows}, False
        return (dict(self.pieces.flat(moc["base_set"], False)), True) if moc["base_set"] else ({}, False)

    def compare(self, needs, have):
        """[(pièce, couleur, quantité voulue, quantité trouvée)] ; les variantes d'un même moule se valent."""
        left = Counter(have)
        result = []
        for (part, color), wanted in sorted(needs.items(), key=lambda line: line[0][1] in bricklink.ANY_COLOR):
            mold = self.pieces.mold(part)
            keys = [k for k in left if k[0] == mold] if color in bricklink.ANY_COLOR else [(mold, color)]
            found = 0
            for key in keys:
                taken = min(wanted - found, left[key])
                left[key] -= taken
                found += taken
            result.append((part, color, wanted, found))
        return result

    def summary(self, row, lines):
        return dict({k: row[k] for k in ("id", "num", "name", "designer", "url", "img_url", "num_parts", "base_set", "profile_id",
                                         "built", "photo_at", "pdf_at")},
                    wanted=sum(line[2] for line in lines), found=sum(line[3] for line in lines))

    def all(self, profile):
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM mocs ORDER BY added_at DESC,id DESC").fetchall()
            ready = self.pieces.usable()
            have = self.stock(db, profile) if rows and ready else {}
            return {"ready": ready, "key": bool(self.setting(db, "rebrickable_key")),
                    "mocs": [self.summary(r, self.compare(self.needs(db, r)[0], have) if ready else []) for r in rows]}

    def one(self, moc_id, profile):
        ready = self.pieces.usable()
        with self.store.connect() as db:
            row = self.row(db, moc_id)
            needs, whole_set = self.needs(db, row) if ready else ({}, False)
            lines = self.compare(needs, self.stock(db, profile)) if ready else []
            base = db.execute("SELECT name FROM sets WHERE set_num=?", (row["base_set"],)).fetchone()
        about = self.pieces.describe([line[:2] for line in lines]) if lines else []
        return dict(self.summary(row, lines), ready=ready, whole_set=whole_set, base_name=base["name"] if base else "",
                    parts=[dict(info, quantity=wanted, found=found) for info, (_, _, wanted, found) in zip(about, lines)])

    # -- achat -------------------------------------------------------------
    def codes(self, nums):
        """Numéros BrickLink donnés par Rebrickable, gardés sur le NAS. Sans clé, seuls ceux déjà connus."""
        with self.store.connect() as db:
            key = self.setting(db, "rebrickable_key")
            known = {r["part"]: r["code"] for r in db.execute("SELECT part,code FROM bricklink_parts")}
        missing = [n for n in nums if n not in known and re.fullmatch(r"[\w.-]+", n)] if key else []
        for start in range(0, len(missing), 100):
            block = missing[start:start + 100]
            if start:
                time.sleep(PAUSE)
            answer = ask(key, "parts/", part_nums=",".join(block), page_size=1000) or {}
            found = {p["part_num"]: ((p.get("external_ids") or {}).get("BrickLink") or [""])[0] for p in answer.get("results") or []}
            known.update((n, found.get(n, "")) for n in block)
            with self.store.write_lock, self.store.connect() as db:
                db.executemany("INSERT OR REPLACE INTO bricklink_parts VALUES(?,?)", [(n, known[n]) for n in block])
        return known

    def shopping(self, moc_id, profile):
        detail = self.one(moc_id, profile)
        missing = [p for p in detail["parts"] if p["quantity"] > p["found"]]
        warning = ""
        try:
            known = self.codes(sorted({p["num"] for p in missing}))
        except MocError as exc:
            known, warning = {}, str(exc)
        lines, manual = [], []
        for part in missing:
            quantity = part["quantity"] - part["found"]
            code = bricklink.part_code(part["num"], part["name"], known.get(part["num"]))
            color = 0 if bricklink.sticker_sheet(part["name"]) else bricklink.COLORS.get(part["color_id"])
            if code and color is not None:
                lines.append((code, color, quantity))
            else:
                manual.append(dict(part, quantity=quantity))
        return {"xml": bricklink.wanted_list(lines) if lines else "", "count": sum(line[2] for line in lines),
                "manual": manual, "url": bricklink.UPLOAD, "warning": warning}

    # -- idées -------------------------------------------------------------
    def set_key(self, key):
        if key and ask(key, "colors/", page_size=1) is None:
            raise MocError("Rebrickable ne répond pas comme prévu.")

    def stale(self, db):
        return [r["set_num"] for r in db.execute(
            "SELECT DISTINCT i.set_num FROM items i JOIN sets s ON s.set_num=i.set_num LEFT JOIN moc_ideas m ON m.set_num=i.set_num "
            "WHERE s.custom=0 AND (m.fetched_at IS NULL OR m.fetched_at<?)", (int(time.time()) - IDEAS_AGE,))]

    def ideas(self, retry=False):
        """MOC faisables avec un seul des sets possédés ; lance la recherche pour les sets pas encore vus."""
        with self.store.connect() as db:
            key = self.setting(db, "rebrickable_key")
            todo = self.stale(db) if key else []
            mine = {r["num"]: r["id"] for r in db.execute("SELECT num,id FROM mocs WHERE num<>''")}
            found = {}
            for row in db.execute("SELECT m.set_num,m.data,s.name FROM moc_ideas m JOIN sets s ON s.set_num=m.set_num "
                                  "WHERE m.set_num IN (SELECT set_num FROM items) ORDER BY s.name"):
                for idea in json.loads(row["data"]):
                    entry = found.setdefault(idea["num"], dict(idea, sets=[], moc_id=mine.get(idea["num"])))
                    entry["sets"].append({"set_num": row["set_num"], "name": row["name"]})
        if todo and (retry or not self.error):
            self.start(key, todo)
        return {"key": bool(key), "running": self.running, "progress": self.progress, "error": self.error, "ideas": list(found.values())}

    def start(self, key, todo):
        with self.lock:
            if self.running:
                return
            self.running, self.error, self.progress = True, "", (0, len(todo))
        threading.Thread(target=self.search, args=(key, todo), daemon=True).start()

    def search(self, key, todo):
        try:
            for index, num in enumerate(todo):
                found, page = [], 1
                while page <= 10:
                    answer = ask(key, "sets/%s/alternates/" % urllib.parse.quote(num), page=page, page_size=100) or {}
                    for moc in answer.get("results") or []:
                        found.append({"num": str(moc.get("set_num") or ""), "name": str(moc.get("name") or ""),
                                      "designer": str(moc.get("designer_name") or ""), "url": str(moc.get("moc_url") or ""),
                                      "img_url": str(moc.get("moc_img_url") or ""), "num_parts": int(moc.get("num_parts") or 0)})
                    page += 1
                    time.sleep(PAUSE)
                    if not answer.get("next"):
                        break
                with self.store.write_lock, self.store.connect() as db:
                    db.execute("INSERT OR REPLACE INTO moc_ideas VALUES(?,?,?)", (num, json.dumps([m for m in found if m["num"]]), int(time.time())))
                self.progress = (index + 1, len(todo))
        except MocError as exc:
            self.error = str(exc)
        except Exception:
            log.exception("Recherche de MOC")
            self.error = "La recherche de MOC a échoué."
        finally:
            self.running = False
