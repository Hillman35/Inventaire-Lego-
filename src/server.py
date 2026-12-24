#!/usr/bin/env python3
"""Inventaire LEGO : serveur web autonome pour NAS Synology.

Uniquement la bibliothèque standard, compatible Python 3.8 (celui de DSM 7).
"""
import argparse
import csv
import gzip
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import dsm
import manuals
import mocs
import pieces
import sources
import update

VERSION = "1.8.0"
BUILD = "0009"      # augmente à chaque paquet publié
ROOT = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(ROOT, "web")

CATALOG_URL = os.environ.get("INVLEGO_CATALOG_URL", "https://cdn.rebrickable.com/media/downloads")
UPC_URL = os.environ.get("INVLEGO_UPC_URL", "https://api.upcitemdb.com/prod/trial/lookup")
OPF_URL = os.environ.get("INVLEGO_OPF_URL", "https://world.openproductsfacts.org/api/v2/product")
USER_AGENT = "InventaireLego/" + VERSION
CATALOG_MAX_AGE = 7 * 86400
SESSION_AGE = 180 * 86400
IMAGE_HOST = "https://cdn.rebrickable.com/"
MAX_IMAGES = 2000
MAX_PART_IMAGES = 12000     # environ 4 Ko chacune
MAX_BODY = 8 * 1024 * 1024
STATES = ("", "neuf", "monte", "demonte", "incomplet")

log = logging.getLogger("inventaire")

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
  color TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS themes(id INTEGER PRIMARY KEY, name TEXT NOT NULL, parent_id INTEGER);
CREATE TABLE IF NOT EXISTS sets(
  set_num TEXT PRIMARY KEY, name TEXT NOT NULL, year INTEGER, theme_id INTEGER, root_theme_id INTEGER,
  num_parts INTEGER NOT NULL DEFAULT 0, img_url TEXT NOT NULL DEFAULT '', custom INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS sets_year ON sets(year DESC);
CREATE INDEX IF NOT EXISTS sets_root ON sets(root_theme_id);
CREATE TABLE IF NOT EXISTS items(
  profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  set_num TEXT NOT NULL REFERENCES sets(set_num),
  quantity INTEGER NOT NULL, state TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
  added_at INTEGER NOT NULL, PRIMARY KEY(profile_id, set_num));
CREATE INDEX IF NOT EXISTS items_set ON items(set_num);
CREATE TABLE IF NOT EXISTS barcodes(code TEXT PRIMARY KEY, set_num TEXT NOT NULL, created_at INTEGER NOT NULL,
  source TEXT NOT NULL DEFAULT 'moi');
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, expires_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def age_of(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def fold(text):
    """Minuscules sans accents, pour comparer des noms."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).casefold().strip()


def as_int(value, label, low, high):
    if isinstance(value, bool):
        raise ApiError(400, label + " invalide.")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ApiError(400, label + " invalide.")
    if not low <= number <= high:
        raise ApiError(400, label + " invalide.")
    return number


def as_text(value, label, limit, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError(400, label + " invalide.")
    value = value.strip()
    if required and not value:
        raise ApiError(400, label + " obligatoire.")
    if len(value) > limit:
        raise ApiError(400, "%s : %d caractères maximum." % (label, limit))
    return value


def http_get(url, timeout=12, limit=64 * 1024 * 1024):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Réponse trop volumineuse")
    return data


class Store:
    def __init__(self, path):
        self.path = path
        self.write_lock = threading.RLock()
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            if "source" not in [c["name"] for c in db.execute("PRAGMA table_info(barcodes)")]:   # version 1.0
                db.execute("ALTER TABLE barcodes ADD COLUMN source TEXT NOT NULL DEFAULT 'moi'")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=20, factory=Connection)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db


class Connection(sqlite3.Connection):
    """Valide (ou annule) puis ferme la connexion en sortie de bloc `with`."""

    def __exit__(self, *exc):
        try:
            return super().__exit__(*exc)
        finally:
            self.close()


def get_setting(db, key, default=""):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def put_setting(db, key, value):
    db.execute("INSERT INTO settings(key,value) VALUES(?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


# --------------------------------------------------------------- catalogue

class Catalog:
    """Copie locale du catalogue Rebrickable, rafraîchie chaque semaine."""

    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.running = False
        self.error = ""
        self.after_weekly = None    # suite de la mise à jour hebdomadaire : les codes-barres

    def status(self, db):
        count = db.execute("SELECT COUNT(*) FROM sets WHERE custom=0").fetchone()[0]
        return {"count": count, "updated_at": int(get_setting(db, "catalog_at", "0")),
                "running": self.running, "error": self.error}

    def start_refresh(self):
        with self.lock:
            if self.running:
                return False
            self.running = True
        threading.Thread(target=self._refresh, daemon=True).start()
        return True

    def _refresh(self):
        try:
            self.load(self._rows("themes"), self._rows("sets"))
            self.error = ""
            log.info("Catalogue mis à jour")
        except Exception as exc:
            log.exception("Échec de la mise à jour du catalogue")
            self.error = "Téléchargement du catalogue impossible (%s)." % (
                getattr(exc, "reason", None) or exc)
        finally:
            self.running = False
            if self.after_weekly:
                self.after_weekly()

    @staticmethod
    def _rows(name):
        data = http_get("%s/%s.csv.gz" % (CATALOG_URL, name), timeout=60)
        text = gzip.decompress(data).decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(text)))

    def load(self, themes, sets):
        parents = {int(t["id"]): int(t["parent_id"]) if t["parent_id"] else None for t in themes}

        def root_of(theme):
            seen = set()
            while parents.get(theme) and theme not in seen:
                seen.add(theme)
                theme = parents[theme]
            return theme

        if len(sets) < 1 or not parents:
            raise ValueError("fichier vide")
        theme_rows = [(int(t["id"]), t["name"], parents[int(t["id"])]) for t in themes]
        set_rows = [(s["set_num"], s["name"], int(s["year"]), int(s["theme_id"]),
                     root_of(int(s["theme_id"])), int(s["num_parts"] or 0), s.get("img_url") or "")
                    for s in sets]
        with self.store.write_lock, self.store.connect() as db:
            db.execute("DELETE FROM themes")
            db.executemany("INSERT INTO themes VALUES(?,?,?)", theme_rows)
            db.executemany(
                "INSERT INTO sets(set_num,name,year,theme_id,root_theme_id,num_parts,img_url,custom) "
                "VALUES(?,?,?,?,?,?,?,0) ON CONFLICT(set_num) DO UPDATE SET name=excluded.name,"
                "year=excluded.year,theme_id=excluded.theme_id,root_theme_id=excluded.root_theme_id,"
                "num_parts=excluded.num_parts,img_url=excluded.img_url,custom=0", set_rows)
            put_setting(db, "catalog_at", int(time.time()))

    def keep_fresh(self):
        while True:
            try:
                with self.store.connect() as db:
                    age = time.time() - int(get_setting(db, "catalog_at", "0"))
                if age > CATALOG_MAX_AGE:
                    self.start_refresh()
            except Exception:
                log.exception("Vérification du catalogue")
            time.sleep(3600)


# --------------------------------------------------------- identification

def normalize_code(raw):
    """Un même produit donne le même code, lu en UPC-A (12) ou en EAN-13."""
    code = re.sub(r"\s+", "", raw)
    if re.fullmatch(r"\d{8,14}", code):
        return code.lstrip("0").zfill(13)
    return code


def numbers_in(text):
    found = re.findall(r"(?<![\d.,])(\d{3,7})(?:-(\d{1,2}))?(?![\d]|[.,]\d)", text)
    return list(dict.fromkeys(n + "-" + (v or "1") for n, v in found))


UPC_STATE = {"at": 0, "error": ""}   # dernière recherche en ligne, montrée dans les réglages


def lookup_titles(code):
    """Nom du produit selon les bases publiques, et si l'une d'elles a refusé faute de quota."""
    titles = []
    try:
        data = json.loads(http_get("%s/%s.json?fields=product_name,brands" % (OPF_URL, code), 8, 2 << 20))
        product = data.get("product") or {}
        if product.get("product_name"):
            titles.append("%s %s" % (product.get("brands") or "", product["product_name"]))
    except Exception as exc:
        log.info("Open Products Facts %s : %s", code, exc)
    if any("lego" in fold(t) and numbers_in(t) for t in titles):
        return titles, False
    # En second, car son accès gratuit est limité en nombre de demandes.
    try:
        data = json.loads(http_get(UPC_URL + "?" + urllib.parse.urlencode({"upc": code}), 8, 2 << 20))
        UPC_STATE.update(at=int(time.time()), error="")
        for item in data.get("items") or []:
            titles.append(" ".join(str(item.get(k) or "") for k in ("brand", "title", "model")))
    except Exception as exc:
        log.info("UPCitemdb %s : %s", code, exc)
        limited = getattr(exc, "code", None) == 429
        UPC_STATE.update(at=int(time.time()), error="Limite gratuite atteinte pour le moment." if limited else "Base injoignable.")
        return titles, limited
    return titles, False


def rank_sets(db, titles):
    """Sets cités par ces textes ; ceux dont le nom y figure aussi passent devant."""
    scored = {}
    for title in titles:
        words = set(re.findall(r"[a-z0-9]{3,}", fold(title)))
        for position, num in enumerate(numbers_in(title)):
            row = db.execute("SELECT * FROM sets WHERE set_num=?", (num,)).fetchone()
            if not row:
                continue
            names = set(re.findall(r"[a-z0-9]{3,}", fold(row["name"]))) - {"lego", "set", "the", "and"}
            score = 10 * len(names & words) / (len(names) or 1) + min(len(num), 8) - position
            sure = len(names & words) * 2 >= (len(names) or 1)
            if num not in scored or score > scored[num][0]:
                scored[num] = score, row, sure
    ranked = sorted(scored.values(), key=lambda entry: -entry[0])
    if not ranked:
        # Certaines fiches n'ont que le nom du set, sans son numéro.
        for title in titles:
            name = re.sub(r"\s+", " ", re.sub(r"\blego\b[®™]?", " ", title, flags=re.I)).strip(" -,")
            rows = db.execute("SELECT * FROM sets WHERE name=? COLLATE NOCASE ORDER BY num_parts DESC LIMIT 6",
                              (name,)).fetchall() if len(name) > 4 else []
            if rows:
                return rows, False
    # Un nombre du titre peut être une année ou un nombre de pièces : si un seul set
    # a aussi le bon nom, c'est lui.
    named = [entry for entry in ranked if entry[2]]
    if len(named) == 1:
        ranked = named
    return [entry[1] for entry in ranked][:6], len(named) == 1


def certain_set(db, title):
    rows, sure = rank_sets(db, [title])
    return rows[0]["set_num"] if sure else ""


# ---------------------------------------------------------------- lectures

def set_dicts(db, rows):
    """Ajoute à chaque set son thème et la liste de ses propriétaires."""
    result = []
    for row in rows:
        result.append({k: row[k] for k in
                       ("set_num", "name", "year", "num_parts", "img_url", "custom", "theme_id")})
    if not result:
        return result
    owners, themes = {}, {}
    nums = [r["set_num"] for r in result]
    for start in range(0, len(nums), 500):
        part = nums[start:start + 500]
        marks = ",".join("?" * len(part))
        for o in db.execute("SELECT * FROM items WHERE set_num IN (%s) ORDER BY profile_id" % marks, part):
            owners.setdefault(o["set_num"], []).append(
                {k: o[k] for k in ("profile_id", "quantity", "state", "note", "added_at")})
    for t in db.execute("SELECT id,name FROM themes"):
        themes[t["id"]] = t["name"]
    for entry in result:
        entry["owners"] = owners.get(entry["set_num"], [])
        entry["theme"] = themes.get(entry.pop("theme_id"), "")
    return result


def one_set(db, num):
    row = db.execute("SELECT * FROM sets WHERE set_num=?", (num,)).fetchone()
    if not row:
        raise ApiError(404, "Ce set est introuvable dans le catalogue.")
    return set_dicts(db, [row])[0]


def search_filter(query, where, args):
    for word in query.split()[:8]:
        like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(s.name LIKE ? ESCAPE '\\' OR s.set_num LIKE ? ESCAPE '\\')")
        args += [like, like[1:]]


SORTS = {
    "recent": "added DESC, s.set_num",
    "number": "CAST(s.set_num AS INTEGER), s.set_num",
    "year": "s.year DESC, CAST(s.set_num AS INTEGER)",
    "oldest": "s.year IS NULL, s.year, CAST(s.set_num AS INTEGER)",
    "parts": "s.num_parts DESC, s.set_num",
    "name": "s.name COLLATE NOCASE, s.set_num",
}


class Api:
    def __init__(self, store, catalog, ports):
        self.store = store
        self.catalog = catalog
        self.ports = ports
        self.failures = {}
        self.dsm_sessions = dsm.Sessions()
        self.manuals = manuals.Manuals()
        self.pieces = pieces.Pieces(os.path.dirname(store.path), lambda: CATALOG_URL, USER_AGENT)
        self.mocs = mocs.Mocs(store, get_setting, self.pieces)
        self.updates = update.Updates(VERSION + "-" + BUILD)
        self.barcodes = sources.Barcodes(store, (get_setting, put_setting), normalize_code, certain_set)
        catalog.after_weekly = self.scan_barcodes
        self.failures_lock = threading.Lock()

    # -- accès -------------------------------------------------------------
    def locked(self, token):
        with self.store.connect() as db:
            if not get_setting(db, "access_code"):
                return False
            digest = hashlib.sha256((token or "").encode()).hexdigest()
            row = db.execute("SELECT 1 FROM sessions WHERE token_hash=? AND expires_at>?",
                             (digest, int(time.time()))).fetchone()
            return row is None

    @staticmethod
    def hash_code(code, salt):
        return hashlib.pbkdf2_hmac("sha256", code.encode(), bytes.fromhex(salt), 200000).hex()

    def new_session(self, db):
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
        db.execute("INSERT INTO sessions VALUES(?,?)",
                   (hashlib.sha256(token.encode()).hexdigest(), now + SESSION_AGE))
        return token

    def login(self, body, client):
        with self.failures_lock:
            count, since = self.failures.get(client, (0, 0))
            if count >= 5 and time.time() - since < 60:
                raise ApiError(429, "Trop d'essais. Réessaie dans une minute.")
            # Compté avant la vérification : des essais simultanés ne passent pas la limite.
            self.failures[client] = (1 if count >= 5 else count + 1, time.time())
        code = as_text(body.get("code"), "Code", 100, True)
        with self.store.write_lock, self.store.connect() as db:
            stored = get_setting(db, "access_code")
            if stored:
                salt, digest = stored.split(":")
                if not hmac.compare_digest(self.hash_code(code, salt), digest):
                    raise ApiError(403, "Code incorrect.")
            token = self.new_session(db)
        with self.failures_lock:
            self.failures.pop(client, None)
        return {"ok": True, "_session": token}

    def set_access_code(self, body):
        code = as_text(body.get("code"), "Code", 100)
        if code and len(code) < 6:
            raise ApiError(400, "Choisis un code d'au moins 6 caractères.")
        with self.store.write_lock, self.store.connect() as db:
            db.execute("DELETE FROM sessions")
            if not code:
                put_setting(db, "access_code", "")
                return {"ok": True}
            salt = secrets.token_hex(16)
            put_setting(db, "access_code", salt + ":" + self.hash_code(code, salt))
            return {"ok": True, "_session": self.new_session(db)}

    # -- profils -----------------------------------------------------------
    def state(self):
        with self.store.connect() as db:
            profiles = [dict(r) for r in db.execute(
                "SELECT p.id,p.name,p.color,COUNT(i.set_num) AS sets,"
                "COALESCE(SUM(i.quantity),0) AS boxes,COALESCE(SUM(i.quantity*s.num_parts),0) AS parts "
                "FROM profiles p LEFT JOIN items i ON i.profile_id=p.id "
                "LEFT JOIN sets s ON s.set_num=i.set_num GROUP BY p.id ORDER BY p.id")]
            total = db.execute(
                "SELECT COUNT(DISTINCT i.set_num) AS sets,COALESCE(SUM(i.quantity),0) AS boxes,"
                "COALESCE(SUM(i.quantity*s.num_parts),0) AS parts "
                "FROM items i JOIN sets s ON s.set_num=i.set_num").fetchone()
            return {"version": VERSION, "update": self.updates.waiting(), "profiles": profiles, "total": dict(total),
                    "catalog": self.catalog.status(db), "https_port": self.ports.get("https"),
                    "rebrickable": bool(get_setting(db, "rebrickable_key")), "has_code": bool(get_setting(db, "access_code"))}

    def save_profile(self, body, profile_id=None):
        name = as_text(body.get("name"), "Nom", 30, True)
        color = as_text(body.get("color"), "Couleur", 7, True)
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ApiError(400, "Couleur invalide.")
        try:
            with self.store.write_lock, self.store.connect() as db:
                if profile_id is None:
                    cursor = db.execute("INSERT INTO profiles(name,name_key,color,created_at) VALUES(?,?,?,?)",
                                        (name, fold(name), color, int(time.time())))
                    return {"id": cursor.lastrowid}
                cursor = db.execute("UPDATE profiles SET name=?,name_key=?,color=? WHERE id=?",
                                    (name, fold(name), color, profile_id))
                if not cursor.rowcount:
                    raise ApiError(404, "Profil introuvable.")
                return {"id": profile_id}
        except sqlite3.IntegrityError:
            raise ApiError(409, "Un profil porte déjà ce nom.")

    def delete_profile(self, profile_id):
        with self.store.write_lock, self.store.connect() as db:
            if not db.execute("DELETE FROM profiles WHERE id=?", (profile_id,)).rowcount:
                raise ApiError(404, "Profil introuvable.")
        return {"ok": True}

    # -- inventaire --------------------------------------------------------
    def put_item(self, body):
        """`delta` ajoute des exemplaires, `quantity` fixe leur nombre (0 retire le set)."""
        profile_id = as_int(body.get("profile_id"), "Profil", 1, 2 ** 53)
        num = as_text(body.get("set_num"), "Numéro", 30, True)
        with self.store.write_lock, self.store.connect() as db:
            if not db.execute("SELECT 1 FROM profiles WHERE id=?", (profile_id,)).fetchone():
                raise ApiError(404, "Profil introuvable.")
            if not db.execute("SELECT 1 FROM sets WHERE set_num=?", (num,)).fetchone():
                raise ApiError(404, "Ce set est introuvable dans le catalogue.")
            old = db.execute("SELECT * FROM items WHERE profile_id=? AND set_num=?",
                             (profile_id, num)).fetchone()
            quantity = old["quantity"] if old else 0
            if "delta" in body:
                quantity += as_int(body["delta"], "Quantité", -999, 999)
            elif "quantity" in body:
                quantity = as_int(body["quantity"], "Quantité", 0, 999)
            quantity = max(0, min(999, quantity))
            state = as_text(body.get("state", old["state"] if old else ""), "État", 20)
            if state not in STATES:
                raise ApiError(400, "État invalide.")
            note = as_text(body.get("note", old["note"] if old else ""), "Note", 500)
            if quantity == 0:
                db.execute("DELETE FROM items WHERE profile_id=? AND set_num=?", (profile_id, num))
            else:
                db.execute("INSERT INTO items VALUES(?,?,?,?,?,?) ON CONFLICT(profile_id,set_num) DO UPDATE "
                           "SET quantity=excluded.quantity,state=excluded.state,note=excluded.note",
                           (profile_id, num, quantity, state, note, int(time.time())))
                if body.get("code"):
                    code = normalize_code(as_text(body["code"], "Code", 500))
                    db.execute("INSERT INTO barcodes(code,set_num,created_at) VALUES(?,?,?) ON CONFLICT(code) "
                               "DO UPDATE SET set_num=excluded.set_num,source='moi' "
                               "WHERE set_num<>excluded.set_num", (code, num, int(time.time())))
            return one_set(db, num)

    def inventory(self, query):
        where, args = ["1=1"], []
        profile = query.get("profile", "")
        if profile:
            where.append("i.profile_id=?")
            args.append(as_int(profile, "Profil", 1, 2 ** 53))
        search_filter(query.get("q", ""), where, args)
        if query.get("theme"):
            where.append("s.root_theme_id=?")
            args.append(as_int(query["theme"], "Thème", 0, 2 ** 31))
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT s.*,MAX(i.added_at) AS added FROM items i JOIN sets s ON s.set_num=i.set_num "
                "WHERE %s GROUP BY s.set_num ORDER BY %s" % (
                    " AND ".join(where), SORTS.get(query.get("sort"), SORTS["recent"])), args).fetchall()
            return {"sets": set_dicts(db, rows)}

    # -- catalogue ---------------------------------------------------------
    def image(self, num):
        """Image d'un set, gardée sur le NAS : la page ouverte dans DSM ne peut pas la charger ailleurs."""
        with self.store.connect() as db:
            row = db.execute("SELECT img_url FROM sets WHERE set_num=?", (num,)).fetchone()
        url = row["img_url"] if row else ""
        if not url.startswith(IMAGE_HOST):
            raise ApiError(404, "Pas d'image.")
        return self.kept_image(url, "images", MAX_IMAGES)

    def part_image(self, path):
        if not re.fullmatch(r"(parts|sets|mocs|thumbs)(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+\.(jpg|jpeg|png|webp|gif)", path):
            raise ApiError(404, "Pas d'image.")
        return self.kept_image(pieces.MEDIA + path, "images-pieces", MAX_PART_IMAGES)

    def kept_image(self, url, name, most):
        folder = os.path.join(os.path.dirname(self.store.path), name)
        path = os.path.join(folder, hashlib.sha256(url.encode()).hexdigest())
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except OSError:
            try:
                data = http_get(url, 15, 8 << 20)
            except Exception as exc:
                log.info("Image %s : %s", url, exc)
                raise ApiError(502, "Image indisponible.")
            os.makedirs(folder, exist_ok=True)
            if len(os.listdir(folder)) >= most:     # place faite par lots, pour ne pas trier à chaque image
                saved = sorted((os.path.join(folder, n) for n in os.listdir(folder)), key=age_of)
                for old in saved[:most // 10]:
                    try:
                        os.remove(old)
                    except OSError:
                        pass
            temporary = "%s.%d" % (path, threading.get_ident())
            with open(temporary, "wb") as handle:
                handle.write(data)
            os.replace(temporary, path)
        for start, kind in ((b"\xff\xd8", "image/jpeg"), (b"\x89PNG", "image/png"), (b"RIFF", "image/webp"), (b"GIF8", "image/gif")):
            if data.startswith(start):
                return data, kind
        raise ApiError(502, "Image illisible.")

    def list_parts(self, query):
        """Pièces d'un set, ou d'une figurine (numéro « fig-… »)."""
        num = query.get("num", "")
        ready = self.pieces.status()
        fig = self.pieces.fig(num) if ready["updated_at"] and num.startswith("fig-") else None
        with self.store.connect() as db:
            about = {"num": num, "name": fig["name"], "num_parts": fig["parts"]} if fig else None
            if not about:
                entry = one_set(db, num)
                about = {"num": num, "name": entry["name"], "num_parts": entry["num_parts"]}
            answer = dict(about, ready=bool(ready["updated_at"]), running=ready["running"], error=ready["error"],
                          parts=[], figs=[], subsets=[])
            if answer["ready"]:
                answer.update(self.pieces.of(num) or {})
            for inner in answer["subsets"]:
                row = db.execute("SELECT name FROM sets WHERE set_num=?", (inner["num"],)).fetchone()
                inner["name"] = row["name"] if row else inner["num"]
        return answer

    def sets_with(self, query):
        """Sets possédés qui contiennent une pièce ; `inside` est son nombre dans un exemplaire."""
        found = self.mocs.sets_with(as_text(query.get("part"), "Pièce", 40, True), as_int(query.get("color"), "Couleur", -1, 100000),
                                    as_int(query.get("profile") or 0, "Profil", 0, 2 ** 53))
        with self.store.connect() as db:
            sets = [dict(one_set(db, num), inside=inside) for num, inside in found.items()]
        return {"sets": sorted(sets, key=lambda s: (-s["inside"], s["set_num"]))}

    def list_manuals(self, query):
        with self.store.connect() as db:
            num = one_set(db, query.get("num", ""))["set_num"]
        try:
            return {"booklets": [{"title": b["title"], "size": b["size"]} for b in self.manuals.booklets(num)]}
        except manuals.ManualError as exc:
            raise ApiError(502, str(exc))

    def open_manual(self, query):
        """(réponse de LEGO à recopier, nom du fichier)"""
        index = as_int(query.get("i", 0), "Livret", 0, 100)
        with self.store.connect() as db:
            entry = one_set(db, query.get("num", ""))
        try:
            answer, count = self.manuals.open(entry["set_num"], index)
        except manuals.ManualError as exc:
            raise ApiError(502, str(exc))
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", entry["name"])
        part = " (%d-%d)" % (index + 1, count) if count > 1 else ""
        return answer, "Notice %s - %s%s.pdf" % (entry["set_num"].split("-")[0], re.sub(r"\s+", " ", name).strip(), part)

    def dsm_check(self, body):
        port = body.get("port")
        return dict(zip(("user", "reason"), self.dsm_sessions.check(
            as_text(body.get("cookie"), "Session", 8000), as_text(body.get("token"), "Jeton", 500),
            as_text(body.get("ip"), "Adresse", 200), as_int(port, "Port", 1, 65535) if port else 0)))

    def search_catalog(self, query):
        where, args = ["1=1"], []
        search_filter(query.get("q", ""), where, args)
        if query.get("theme"):
            where.append("s.root_theme_id=?")
            args.append(as_int(query["theme"], "Thème", 0, 2 ** 31))
        if query.get("year"):
            where.append("s.year=?")
            args.append(as_int(query["year"], "Année", 1900, 2200))
        owned = "EXISTS(SELECT 1 FROM items i WHERE i.set_num=s.set_num%s)"
        owned_args = []
        if query.get("profile"):
            owned = owned % " AND i.profile_id=?"
            owned_args.append(as_int(query["profile"], "Profil", 1, 2 ** 53))
        else:
            owned = owned % ""
        with self.store.connect() as db:
            total, mine = db.execute("SELECT COUNT(*),COALESCE(SUM(%s),0) FROM sets s WHERE %s" % (
                owned, " AND ".join(where)), owned_args + args).fetchone()
            if query.get("owned") in ("yes", "no"):
                where.append(owned if query["owned"] == "yes" else "NOT " + owned)
                args += owned_args
            page = as_int(query.get("page", 0), "Page", 0, 100000)
            order = SORTS[query["sort"] if query.get("sort") in ("oldest", "number", "name", "parts") else "year"]
            exact = query.get("q", "").strip()
            if exact:
                order = "s.set_num<>? , " + order
                args.append(exact if "-" in exact else exact + "-1")
            rows = db.execute("SELECT s.* FROM sets s WHERE %s ORDER BY %s LIMIT 49 OFFSET ?" % (
                " AND ".join(where), order), args + [page * 48]).fetchall()
            return {"sets": set_dicts(db, rows[:48]), "more": len(rows) > 48,
                    "total": total, "owned": mine}

    def themes(self):
        with self.store.connect() as db:
            found = [dict(r) for r in db.execute(
                "SELECT t.id,t.name,COUNT(*) AS total,MIN(s.year) AS first,MAX(s.year) AS last,"
                "SUM(EXISTS(SELECT 1 FROM items i WHERE i.set_num=s.set_num)) AS owned "
                "FROM sets s JOIN themes t ON t.id=s.root_theme_id GROUP BY t.id ORDER BY t.name COLLATE NOCASE")]
            # Le thème est illustré par son plus gros set récent : avec MAX, SQLite donne les colonnes de cette ligne.
            faces = {r["root_theme_id"]: r for r in db.execute(
                "SELECT s.root_theme_id,s.set_num,s.img_url,MAX(s.num_parts) FROM sets s JOIN (SELECT root_theme_id AS root,"
                "MAX(year) AS last FROM sets WHERE img_url<>'' GROUP BY root_theme_id) r ON r.root=s.root_theme_id "
                "WHERE s.img_url<>'' AND s.year>=r.last-2 GROUP BY s.root_theme_id")}
            for theme in found:
                face = faces.get(theme["id"])
                theme.update(set_num=face["set_num"] if face else "", img_url=face["img_url"] if face else "")
            return {"themes": found}

    def add_custom(self, body):
        num = as_text(body.get("set_num"), "Numéro", 20, True)
        if not re.fullmatch(r"[A-Za-z0-9]+(-\d{1,2})?", num):
            raise ApiError(400, "Le numéro ne peut contenir que des lettres et des chiffres.")
        num = num if "-" in num else num + "-1"
        name = as_text(body.get("name"), "Nom", 120, True)
        parts = as_int(body.get("num_parts") or 0, "Nombre de pièces", 0, 100000)
        with self.store.write_lock, self.store.connect() as db:
            db.execute("INSERT OR IGNORE INTO sets(set_num,name,num_parts,custom) VALUES(?,?,?,1)",
                       (num, name, parts))
            return one_set(db, num)

    def scan(self, body):
        raw = as_text(body.get("code"), "Code", 500, True)
        code = normalize_code(raw)
        with self.store.connect() as db:
            known = db.execute("SELECT s.* FROM barcodes b JOIN sets s ON s.set_num=b.set_num "
                               "WHERE b.code=?", (code,)).fetchone()
            if known:
                return {"code": code, "sure": True, "sets": set_dicts(db, [known])}
        titles, limited = lookup_titles(code) if re.fullmatch(r"\d{13}", code) else ([raw], False)
        with self.store.connect() as db:
            rows, sure = rank_sets(db, titles)
            # Un numéro de set scanné ou tapé seul ne laisse pas de doute.
            sure = sure or (len(rows) == 1 and re.fullmatch(r"\d{4,7}(-\d{1,2})?", raw) is not None)
            return {"code": code, "sure": sure, "limited": limited, "sets": set_dicts(db, rows)}

    # -- bases LEGO --------------------------------------------------------
    def scan_barcodes(self):
        with self.store.connect() as db:
            names = ["opf"] + (["brickset"] if get_setting(db, "brickset_key") else [])
        return self.barcodes.start(names)

    def sources(self):
        with self.store.connect() as db:
            return dict(self.barcodes.status(db), catalog=self.catalog.status(db), upc=dict(UPC_STATE),
                        pieces=self.pieces.status(), rebrickable_key=bool(get_setting(db, "rebrickable_key")))

    def scan_source(self, body):
        """`all` lit le catalogue, puis les codes-barres à la suite, et les pièces en même temps."""
        name = body.get("source")
        if name in ("all", "pieces"):
            started = self.pieces.start()
            if name == "pieces":
                return {"started": started}
        if name in ("all", "rebrickable"):
            return {"started": self.catalog.start_refresh()}
        if name not in ("opf", "brickset"):
            raise ApiError(400, "Base inconnue.")
        return {"started": self.barcodes.start([name])}

    def set_brickset_key(self, body):
        key = as_text(body.get("key"), "Clé", 100)
        if key:
            try:
                sources.brickset("checkKey", apiKey=key)
            except sources.SourceError as exc:
                raise ApiError(400, str(exc))
        with self.store.write_lock, self.store.connect() as db:
            put_setting(db, "brickset_key", key)
            put_setting(db, "brickset_error", "")
        if key:
            self.barcodes.start(["brickset"])
        return {"ok": True}

    # -- MOC ---------------------------------------------------------------
    @staticmethod
    def moc_fields(body):
        fields = {k: as_text(body.get(k), label, limit) for k, label, limit in (
            ("name", "Nom", 120), ("designer", "Créateur", 80), ("url", "Adresse", 400), ("img_url", "Image", 400), ("base_set", "Set", 30))
            if k in body}
        if fields.get("url") and not re.match(r"https?://", fields["url"]):
            raise ApiError(400, "L'adresse doit commencer par https://")
        if fields.get("img_url") and not fields["img_url"].startswith(IMAGE_HOST):
            fields["img_url"] = ""
        if fields.get("url"):
            fields["num"], designer, name = mocs.about_url(fields["url"])
            fields["designer"] = fields.get("designer") or designer[:80]
            fields["name"] = fields.get("name") or name[:120]
        if "name" in fields and not fields["name"]:
            raise ApiError(400, "Donne un nom au MOC, ou colle l'adresse de sa page Rebrickable.")
        if "num_parts" in body:
            fields["num_parts"] = as_int(body["num_parts"] or 0, "Nombre de pièces", 0, 1000000)
        if "profile_id" in body:
            fields["profile_id"] = as_int(body["profile_id"], "Profil", 1, 2 ** 53) if body["profile_id"] else None
        if "built" in body:
            fields["built"] = 1 if body["built"] else 0
        return fields

    def create_moc(self, body):
        return self.mocs.save(dict({"name": ""}, **self.moc_fields(dict({"name": ""}, **body))))

    def moc_action(self, method, moc_id, action, body):
        if method == "DELETE" and not action:
            return self.mocs.delete(moc_id)
        if method == "PUT" and not action:
            fields = self.moc_fields(body)
            return self.mocs.save(fields, moc_id) if fields else {"id": moc_id}
        if method == "PUT" and action == "parts":
            return self.mocs.import_parts(moc_id, as_text(body.get("text"), "Fichier", 4 << 20, True))
        if method == "PUT" and action == "file":
            return self.mocs.receive(moc_id, body.get("kind"), as_int(body.get("offset"), "Position", 0, 2 ** 40),
                                     as_int(body.get("total"), "Taille", 1, 2 ** 40), body.get("data"))
        raise ApiError(404, "Adresse inconnue.")

    def moc_file(self, query):
        """(chemin, nom du fichier) de la photo ou de la notice."""
        moc_id, kind = as_int(query.get("id"), "MOC", 1, 2 ** 53), query.get("kind")
        with self.store.connect() as db:
            row = self.mocs.row(db, moc_id)
        path = self.mocs.path(moc_id, "pdf" if kind == "pdf" else "photo")
        if not os.path.isfile(path):
            raise ApiError(404, "Fichier absent.")
        return path, "Notice %s.pdf" % re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", row["name"])).strip()

    def set_rebrickable_key(self, body):
        key = as_text(body.get("key"), "Clé", 100)
        if key and not re.fullmatch(r"[\w-]+", key):
            raise ApiError(400, "Cette clé contient des caractères inattendus.")
        self.mocs.set_key(key)
        with self.store.write_lock, self.store.connect() as db:
            put_setting(db, "rebrickable_key", key)
        self.mocs.error = ""
        return {"ok": True}

    # -- import et export --------------------------------------------------
    def export_csv(self):
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";")
        writer.writerow(["profil", "numero", "nom", "annee", "pieces", "quantite", "etat", "note"])
        with self.store.connect() as db:
            for r in db.execute("SELECT p.name AS profile,s.*,i.quantity,i.state,i.note FROM items i "
                                "JOIN profiles p ON p.id=i.profile_id JOIN sets s ON s.set_num=i.set_num "
                                "ORDER BY p.id,s.set_num"):
                # Une apostrophe empêche un tableur d'exécuter le texte comme une formule.
                cells = [r["profile"], r["set_num"], r["name"], r["year"] or "", r["num_parts"],
                         r["quantity"], r["state"], r["note"]]
                writer.writerow(["'" + c if isinstance(c, str) and c[:1] in ("=", "+", "-", "@") else c
                                 for c in cells])
        return "\ufeff" + out.getvalue()

    def import_csv(self, body):
        text = body.get("csv")
        if not isinstance(text, str) or not text.strip():
            raise ApiError(400, "Fichier vide.")
        text = text.lstrip("\ufeff")
        first = text.splitlines()[0]
        reader = csv.DictReader(io.StringIO(text), delimiter=";" if ";" in first else ",")
        if not {"profil", "numero"} <= set(reader.fieldnames or []):
            raise ApiError(400, "Le fichier doit avoir au moins les colonnes « profil » et « numero ».")

        def cell(row, key):
            value = (row.get(key) or "").strip()
            return value[1:] if value[:2] in ("'=", "'+", "'-", "'@") else value

        done, skipped, now = 0, [], int(time.time())
        colors = ["#D7263D", "#1D5FBF", "#F2B705", "#1E8A4C", "#E8731A", "#7A4FBF"]
        with self.store.write_lock, self.store.connect() as db:
            profiles = {r["name_key"]: r["id"] for r in db.execute("SELECT * FROM profiles")}
            for row in reader:
                name, num = cell(row, "profil")[:30], cell(row, "numero")
                if num and "-" not in num:
                    num += "-1"
                if not name or not re.fullmatch(r"[A-Za-z0-9]+-\d{1,2}", num):
                    skipped.append(num or "ligne %d" % reader.line_num)
                    continue
                if not db.execute("SELECT 1 FROM sets WHERE set_num=?", (num,)).fetchone():
                    title = cell(row, "nom")[:120]
                    if not title:
                        skipped.append(num)
                        continue
                    pieces = cell(row, "pieces")
                    db.execute("INSERT INTO sets(set_num,name,num_parts,custom) VALUES(?,?,?,1)",
                               (num, title, int(pieces) if re.fullmatch(r"[0-9]{1,6}", pieces) else 0))
                key = fold(name)
                if key not in profiles:
                    profiles[key] = db.execute(
                        "INSERT INTO profiles(name,name_key,color,created_at) VALUES(?,?,?,?)",
                        (name, key, colors[len(profiles) % len(colors)], now)).lastrowid
                quantity = cell(row, "quantite")
                quantity = int(quantity) if re.fullmatch(r"[0-9]{1,3}", quantity) else 1
                state = cell(row, "etat")
                db.execute("INSERT INTO items VALUES(?,?,?,?,?,?) ON CONFLICT(profile_id,set_num) DO UPDATE "
                           "SET quantity=excluded.quantity,state=excluded.state,note=excluded.note",
                           (profiles[key], num, max(1, quantity), state if state in STATES else "",
                            cell(row, "note")[:500], now))
                done += 1
        return {"imported": done, "skipped": skipped[:20], "skipped_count": len(skipped)}


# --------------------------------------------------------------------- HTTP

CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob: https://cdn.rebrickable.com; media-src 'self' blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'self'")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "InventaireLego"
    sys_version = ""
    timeout = 60
    api = None

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.client_address[0], fmt % args)

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def dispatch(self, method):
        try:
            url = urllib.parse.urlsplit(self.path)
            if url.path.startswith("/api/"):
                body = self.read_body(method)
                self.call(method, url.path[5:], dict(urllib.parse.parse_qsl(url.query)), body)
            elif url.path == "/paquets" and method in ("GET", "POST"):
                self.drain()
                self.send_json(self.api.updates.feed())     # lu par le Centre de paquets, sans secret
            elif (method, url.path) == ("POST", "/dsm-check"):
                body = self.read_body(method)
                # Réservé à dsm_cgi.py ; un proxy inversé ajoute toujours cet en-tête.
                if self.client_address[0] not in ("127.0.0.1", "::ffff:127.0.0.1") or self.headers.get("X-Forwarded-For"):
                    raise ApiError(404, "Adresse inconnue.")
                self.send_json(self.api.dsm_check(body))
            elif method == "GET":
                self.serve_file(url.path)
            else:
                raise ApiError(405, "Méthode refusée.")
        except ApiError as exc:
            self.send_json({"error": exc.message}, exc.status)
        except mocs.MocError as exc:
            self.send_json({"error": str(exc)}, 400)
        except (ConnectionError, socket.timeout, ssl.SSLError):
            self.close_connection = True
        except Exception:
            log.exception("%s %s", method, self.path)
            self.send_json({"error": "Erreur interne. Le journal du paquet donne le détail."}, 500)

    def drain(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            raise ApiError(413, "Fichier trop volumineux.")
        return self.rfile.read(length)

    def read_body(self, method):
        if method == "GET":
            return {}
        raw = self.drain()
        # En-tête impossible à poser depuis un autre site : bloque les requêtes forgées.
        if self.headers.get("X-Requested-With") != "inventaire":
            raise ApiError(403, "Requête refusée.")
        if not raw:
            return {}
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise ApiError(400, "Requête invalide.")
        return body

    def session_token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == "invlego":
                return value
        return ""

    def call(self, method, path, query, body):
        api = self.api
        if (method, path) == ("POST", "login"):
            return self.send_json(api.login(body, self.client_address[0]))
        if api.locked(self.session_token()):
            raise ApiError(401, "Code d'accès demandé.")
        profile = re.fullmatch(r"profiles/(\d{1,15})", path)
        moc = re.fullmatch(r"mocs/(\d{1,15})(?:/(parts|file))?", path)
        scope = as_int(query.get("profile") or 0, "Profil", 0, 2 ** 53) if path.startswith("moc") else 0
        if moc and method != "GET":
            result = api.moc_action(method, int(moc.group(1)), moc.group(2), body)
        elif moc:
            result = api.mocs.one(int(moc.group(1)), scope)
        elif method == "GET" and path == "moc-file":
            return self.send_moc_file(*api.moc_file(query))
        elif profile and method == "PUT":
            result = api.save_profile(body, int(profile.group(1)))
        elif profile and method == "DELETE":
            result = api.delete_profile(int(profile.group(1)))
        elif method == "GET" and path == "export.csv":
            return self.send_bytes(api.export_csv().encode("utf-8"), "text/csv; charset=utf-8", extra={
                "Content-Disposition": 'attachment; filename="inventaire-lego.csv"'})
        elif method == "GET" and path == "loose.csv":
            return self.send_bytes(api.mocs.export_loose(as_int(query.get("profile") or 0, "Profil", 0, 2 ** 53)).encode("utf-8"),
                                   "text/csv; charset=utf-8", extra={"Content-Disposition": 'attachment; filename="pieces-en-vrac.csv"'})
        elif method == "GET" and path == "image":
            data, kind = api.image(query.get("num", ""))
            return self.send_bytes(data, kind, extra={"Cache-Control": "private, max-age=2592000"})
        elif method == "GET" and path == "part-image":
            data, kind = api.part_image(query.get("path", ""))
            return self.send_bytes(data, kind, extra={"Cache-Control": "private, max-age=2592000"})
        elif method == "GET" and path == "manual":
            return self.send_manual(*api.open_manual(query))
        elif method == "GET" and path == "set":
            with api.store.connect() as db:
                result = one_set(db, query.get("num", ""))
        else:
            routes = {
                ("GET", "state"): api.state,
                ("GET", "themes"): api.themes,
                ("GET", "inventory"): lambda: api.inventory(query),
                ("GET", "catalog"): lambda: api.search_catalog(query),
                ("GET", "parts"): lambda: api.list_parts(query),
                ("GET", "manuals"): lambda: api.list_manuals(query),
                ("GET", "sources"): api.sources,
                ("POST", "sources/scan"): lambda: api.scan_source(body),
                ("PUT", "sources/brickset-key"): lambda: api.set_brickset_key(body),
                ("PUT", "sources/rebrickable-key"): lambda: api.set_rebrickable_key(body),
                ("GET", "mocs"): lambda: api.mocs.all(scope),
                ("POST", "mocs"): lambda: api.create_moc(body),
                ("GET", "stock"): lambda: api.mocs.inventory(query, as_int(query.get("page", 0), "Page", 0, 100000),
                                                             as_int(query.get("profile") or 0, "Profil", 0, 2 ** 53)),
                ("GET", "stock/sets"): lambda: api.sets_with(query),
                ("GET", "part-search"): lambda: api.mocs.find_parts(as_text(query.get("q"), "Recherche", 80, True)),
                ("GET", "part-colors"): lambda: api.mocs.part_colors(query.get("part", "")),
                ("PUT", "loose"): lambda: api.mocs.put_loose(
                    as_int(body.get("profile_id"), "Profil", 1, 2 ** 53), as_text(body.get("part"), "Pièce", 40, True),
                    as_int(body.get("color"), "Couleur", -1, 100000), as_int(body.get("delta"), "Quantité", -100000, 100000)),
                ("POST", "loose/import"): lambda: api.mocs.add_loose(
                    as_int(body.get("profile_id"), "Profil", 1, 2 ** 53), mocs.read_list(as_text(body.get("text"), "Fichier", 4 << 20, True))),
                ("GET", "moc-ideas"): lambda: api.mocs.ideas("retry" in query),
                ("GET", "moc-shopping"): lambda: api.mocs.shopping(as_int(query.get("id"), "MOC", 1, 2 ** 53), scope),
                ("GET", "update"): lambda: api.updates.view("force" in query),
                ("POST", "profiles"): lambda: api.save_profile(body),
                ("PUT", "items"): lambda: api.put_item(body),
                ("POST", "sets"): lambda: api.add_custom(body),
                ("POST", "scan"): lambda: api.scan(body),
                ("POST", "import"): lambda: api.import_csv(body),
                ("PUT", "access-code"): lambda: api.set_access_code(body),
            }
            if (method, path) not in routes:
                raise ApiError(404, "Adresse inconnue.")
            result = routes[(method, path)]()
        self.send_json(result)

    def send_moc_file(self, path, name):
        with open(path, "rb") as handle:
            if path.endswith(".photo"):
                data = handle.read()
                kind = "image/png" if data.startswith(b"\x89PNG") else "image/webp" if data.startswith(b"RIFF") else \
                    "image/gif" if data.startswith(b"GIF8") else "image/jpeg"
                return self.send_bytes(data, kind, extra={"Cache-Control": "private, max-age=2592000"})
            self.send_pdf(handle, name, os.fstat(handle.fileno()).st_size)

    def send_manual(self, answer, name):
        with answer:
            self.send_pdf(answer, name, answer.headers.get("Content-Length"))

    def send_pdf(self, source, name, size):
        """Recopie le PDF au fur et à mesure : une notice peut peser plusieurs centaines de Mo."""
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Disposition", "attachment; filename=\"notice.pdf\"; filename*=UTF-8''"
                         + urllib.parse.quote(name))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if size:
            self.send_header("Content-Length", str(size))
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        try:
            shutil.copyfileobj(source, self.wfile, 1 << 18)
        except OSError as exc:      # l'en-tête est parti : couper, plutôt qu'écrire une erreur dans le PDF
            log.info("Notice interrompue : %s", exc)

    def serve_file(self, path):
        name = urllib.parse.unquote(path).lstrip("/") or "index.html"
        full = os.path.realpath(os.path.join(WEB, name))
        if not full.startswith(os.path.realpath(WEB) + os.sep) or not os.path.isfile(full):
            return self.send_bytes(b"Introuvable", "text/plain; charset=utf-8", 404)
        kind = {".wasm": "application/wasm", ".js": "text/javascript", ".woff2": "font/woff2",
                ".webmanifest": "application/manifest+json"}.get(
                    os.path.splitext(full)[1]) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        if kind.startswith("text/") or kind.endswith("json"):
            kind += "; charset=utf-8"
        etag = '"%s-%x"' % (VERSION, int(os.path.getmtime(full)))
        if self.headers.get("If-None-Match") == etag:
            return self.send_bytes(b"", kind, 304, {"ETag": etag})
        with open(full, "rb") as handle:
            self.send_bytes(handle.read(), kind, 200, {"ETag": etag, "Cache-Control": "no-cache"})

    def send_json(self, data, status=200):
        extra = {"Cache-Control": "no-store"}
        token = data.pop("_session", None)
        if token:
            secure = isinstance(self.connection, ssl.SSLSocket) or \
                self.headers.get("X-Forwarded-Proto") == "https"
            extra["Set-Cookie"] = "invlego=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax%s" % (
                token, SESSION_AGE, "; Secure" if secure else "")
        self.send_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8", status, extra)

    def send_bytes(self, data, kind, status=200, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if status != 304:
            self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    context = None

    def process_request_thread(self, request, client_address):
        # Négociation TLS dans le fil de la connexion, pour ne pas bloquer les autres.
        if self.context:
            try:
                request.settimeout(20)
                request = self.context.wrap_socket(request, server_side=True)
            except (OSError, ValueError):
                self.shutdown_request(request)
                return
        super().process_request_thread(request, client_address)


def local_names():
    host = socket.gethostname()
    names = ["DNS:localhost", "IP:127.0.0.1"]
    if re.fullmatch(r"[A-Za-z0-9.-]+", host):
        names += ["DNS:" + host, "DNS:" + host + ".local"]
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # aucun paquet envoyé : révèle seulement l'IP locale
            names.append("IP:" + probe.getsockname()[0])
    except OSError:
        pass
    return names


def ensure_certificate(folder):
    """Certificat autosigné : les navigateurs n'ouvrent la caméra qu'en HTTPS."""
    cert, key = os.path.join(folder, "cert.pem"), os.path.join(folder, "key.pem")
    if os.path.isfile(cert) and os.path.isfile(key) and time.time() - os.path.getmtime(cert) < 700 * 86400:
        return cert, key
    config = os.path.join(folder, "openssl.cnf")
    with open(config, "w") as handle:
        handle.write("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                     "[dn]\nCN=Inventaire LEGO\n[ext]\nbasicConstraints=critical,CA:false\n"
                     "extendedKeyUsage=serverAuth\nsubjectAltName=%s\n" % ",".join(local_names()))
    old_mask = os.umask(0o077)
    try:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "820",
                        "-config", config, "-keyout", key, "-out", cert],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    finally:
        os.umask(old_mask)
    return cert, key


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", required=True)
    parser.add_argument("--port", type=int, default=8380)
    parser.add_argument("--https-port", type=int, default=8381)
    parser.add_argument("--no-catalog", action="store_true", help="ne pas télécharger le catalogue")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s")
    os.makedirs(options.data, exist_ok=True)

    store = Store(os.path.join(options.data, "inventaire.db"))
    catalog = Catalog(store)
    ports = {}
    Handler.api = Api(store, catalog, ports)
    http = Server(("", options.port), Handler)
    servers = [http]
    try:
        cert, key = ensure_certificate(options.data)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
        https = Server(("", options.https_port), Handler)
        https.context = context
        ports["https"] = options.https_port
        servers.append(https)
    except Exception as exc:
        log.error("HTTPS indisponible, scan par photo uniquement : %s", exc)

    if not options.no_catalog:
        threading.Thread(target=catalog.keep_fresh, daemon=True).start()
        threading.Thread(target=Handler.api.pieces.keep_fresh, daemon=True).start()
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("Inventaire LEGO %s prêt sur les ports %s", VERSION, [s.server_port for s in servers])
    while not stop.wait(3600):
        pass
    for server in servers:
        server.shutdown()
    log.info("Arrêt")


if __name__ == "__main__":
    main()
