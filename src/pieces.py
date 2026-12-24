"""Pièces de chaque set, copiées depuis Rebrickable dans une base à part.

Le fichier d'origine compte plus d'un million et demi de lignes : il est lu ligne par ligne, puis
rangé en une liste compressée par inventaire. La nouvelle base ne remplace l'ancienne qu'une fois finie.
"""
import csv
import gzip
import itertools
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import urllib.request
import zlib
from contextlib import closing

MEDIA = "https://cdn.rebrickable.com/media/"
MAX_AGE = 7 * 86400
MAX_FILE = 200 << 20
FORMAT = 2      # augmente quand la base change de forme : l'ancienne est alors recopiée

log = logging.getLogger("inventaire")

SCHEMA = """
CREATE TABLE lists(inventory INTEGER NOT NULL, rows BLOB NOT NULL);
CREATE TABLE inventories(num TEXT PRIMARY KEY, id INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE figs(inventory INTEGER NOT NULL, num TEXT NOT NULL, quantity INTEGER NOT NULL);
CREATE TABLE subsets(inventory INTEGER NOT NULL, num TEXT NOT NULL, quantity INTEGER NOT NULL);
CREATE TABLE parts(num TEXT PRIMARY KEY, name TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE minifigs(num TEXT PRIMARY KEY, name TEXT NOT NULL, parts INTEGER NOT NULL, img TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE elements(part TEXT NOT NULL, color INTEGER NOT NULL, id INTEGER NOT NULL, PRIMARY KEY(part, color)) WITHOUT ROWID;
CREATE TABLE colors(id INTEGER PRIMARY KEY, name TEXT NOT NULL, rgb TEXT NOT NULL, trans INTEGER NOT NULL);
"""

# Noms français des couleurs courantes ; les autres gardent le nom anglais de Rebrickable.
COLORS = {
    "Black": "Noir", "White": "Blanc", "Light Bluish Gray": "Gris clair bleuté", "Dark Bluish Gray": "Gris foncé bleuté",
    "Light Gray": "Gris clair", "Dark Gray": "Gris foncé", "Red": "Rouge", "Dark Red": "Rouge foncé",
    "Yellow": "Jaune", "Bright Light Yellow": "Jaune pâle", "Vibrant Yellow": "Jaune fluo", "Blue": "Bleu",
    "Dark Blue": "Bleu foncé", "Medium Blue": "Bleu moyen", "Bright Light Blue": "Bleu clair", "Sand Blue": "Bleu sable",
    "Dark Azure": "Azur foncé", "Medium Azure": "Azur moyen", "Light Aqua": "Aqua clair", "Dark Turquoise": "Turquoise foncé",
    "Green": "Vert", "Dark Green": "Vert foncé", "Bright Green": "Vert vif", "Medium Green": "Vert moyen",
    "Sand Green": "Vert sable", "Olive Green": "Vert olive", "Yellowish Green": "Vert jaunâtre", "Lime": "Citron vert",
    "Orange": "Orange", "Dark Orange": "Orange foncé", "Bright Light Orange": "Orange clair", "Reddish Orange": "Orange rougeâtre",
    "Brown": "Marron", "Dark Brown": "Marron foncé", "Reddish Brown": "Marron rougeâtre", "Tan": "Beige", "Dark Tan": "Beige foncé",
    "Nougat": "Nougat", "Light Nougat": "Nougat clair", "Medium Nougat": "Nougat moyen", "Coral": "Corail",
    "Bright Pink": "Rose clair", "Dark Pink": "Rose foncé", "Magenta": "Magenta", "Purple": "Violet", "Dark Purple": "Violet foncé",
    "Lavender": "Lavande", "Medium Lavender": "Lavande moyen", "Pearl Gold": "Or perlé", "Metallic Gold": "Or métallisé",
    "Chrome Gold": "Or chromé", "Flat Silver": "Argent mat", "Metallic Silver": "Argent métallisé", "Chrome Silver": "Argent chromé",
    "Pearl Light Gray": "Gris clair perlé", "Pearl Titanium": "Titane perlé",
    "Trans-Clear": "Transparent", "Trans-Red": "Rouge transparent", "Trans-Orange": "Orange transparent",
    "Trans-Yellow": "Jaune transparent", "Trans-Green": "Vert transparent", "Trans-Bright Green": "Vert vif transparent",
    "Trans-Neon Green": "Vert fluo transparent", "Trans-Neon Orange": "Orange fluo transparent",
    "Trans-Light Blue": "Bleu clair transparent", "Trans-Dark Blue": "Bleu foncé transparent", "Trans-Brown": "Fumé transparent",
    "Trans-Purple": "Violet transparent", "Trans-Dark Pink": "Rose foncé transparent",
    "[No Color/Any Color]": "Sans couleur", "[Unknown]": "Couleur inconnue",
}


def short(url):
    return url[len(MEDIA):] if url.startswith(MEDIA) else ""


def shop_code(num, name, element, img):
    """Ce qu'il faut chercher sur BrickLink. Le numéro d'élément LEGO désigne une pièce dans une couleur,
    alors que les numéros de pièces et de couleurs de Rebrickable ne sont pas toujours ceux de BrickLink."""
    sheet = re.match(r"Sticker Sheet for Set (\w+)-1\b", name)
    if sheet:
        return sheet.group(1) + "stk01"
    shown = re.fullmatch(r"parts/elements/(\d+)\.\w+", img)
    return shown.group(1) if shown else str(element or num)


class Pieces:
    def __init__(self, folder, address, agent):
        """`address()` donne le dossier des fichiers Rebrickable."""
        self.path = os.path.join(folder, "pieces.db")
        self.address = address
        self.agent = agent
        self.lock = threading.Lock()
        self.running = False
        self.error = ""
        self.count = None

    def updated_at(self):
        try:
            return int(os.path.getmtime(self.path))
        except OSError:
            return 0

    def outdated(self):
        with closing(self.connect()) as db:
            return db.execute("PRAGMA user_version").fetchone()[0] != FORMAT

    def status(self):
        at = self.updated_at()
        if at and self.count is None:
            with closing(self.connect()) as db:
                self.count = db.execute("SELECT COUNT(DISTINCT i.num) FROM inventories i JOIN lists l ON l.inventory=i.id "
                                        "WHERE i.num NOT LIKE 'fig-%'").fetchone()[0]
        return {"count": self.count or 0, "updated_at": at, "running": self.running, "error": self.error}

    def connect(self):
        db = sqlite3.connect("file:%s?mode=ro" % urllib.request.pathname2url(self.path), uri=True, timeout=20)
        db.row_factory = sqlite3.Row
        return db

    def start(self):
        with self.lock:
            if self.running:
                return False
            self.running = True
        threading.Thread(target=self.refresh, daemon=True).start()
        return True

    def keep_fresh(self):
        folder = os.path.dirname(self.path)
        for name in os.listdir(folder):     # reste d'une copie coupée par un arrêt du NAS
            if name.startswith("pieces-"):
                shutil.rmtree(os.path.join(folder, name), ignore_errors=True)
        while True:
            if time.time() - self.updated_at() > MAX_AGE or self.outdated():
                self.start()
            time.sleep(3600)

    def refresh(self):
        try:
            # Dans le dossier des données : sur un NAS, /tmp est en mémoire vive.
            with tempfile.TemporaryDirectory(prefix="pieces-", dir=os.path.dirname(self.path)) as folder:
                fresh = os.path.join(folder, "pieces.db")
                self.build(folder, fresh)
                os.replace(fresh, self.path)
            self.count, self.error = None, ""
            log.info("Pièces des sets mises à jour")
        except Exception as exc:
            log.exception("Échec de la copie des pièces")
            self.error = "Copie des pièces impossible (%s)." % (getattr(exc, "reason", None) or exc)
        finally:
            self.running = False

    def rows(self, folder, name, *columns):
        """Télécharge un fichier et en donne les colonnes voulues, ligne après ligne."""
        path = os.path.join(folder, name + ".csv.gz")
        request = urllib.request.Request("%s/%s.csv.gz" % (self.address(), name), headers={"User-Agent": self.agent})
        with urllib.request.urlopen(request, timeout=60) as answer, open(path, "wb") as out:
            if int(answer.headers.get("Content-Length") or 0) > MAX_FILE:
                raise ValueError("fichier trop volumineux")
            shutil.copyfileobj(answer, out, 1 << 18)
        with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as text:
            reader = csv.reader(text)
            header = next(reader, [])
            places = [header.index(c) for c in columns]
            for row in reader:
                yield [row[p] for p in places]
        os.remove(path)

    def build(self, folder, path):
        latest = {}
        for key, version, num in self.rows(folder, "inventories", "id", "version", "set_num"):
            if num not in latest or int(version) > latest[num][0]:
                latest[num] = int(version), int(key)
        kept = {key for _, key in latest.values()}
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("PRAGMA synchronous=OFF")
            db.executescript(SCHEMA)
            db.execute("PRAGMA user_version=%d" % FORMAT)
            db.executemany("INSERT INTO inventories VALUES(?,?)", ((num, key) for num, (_, key) in latest.items()))
            db.executemany("INSERT INTO colors VALUES(?,?,?,?)", (
                (int(key), COLORS.get(name, name), rgb, trans.lower() in ("true", "t"))
                for key, name, rgb, trans in self.rows(folder, "colors", "id", "name", "rgb", "is_trans")))
            db.executemany("INSERT INTO parts VALUES(?,?)", self.rows(folder, "parts", "part_num", "name"))
            db.executemany("INSERT INTO minifigs VALUES(?,?,?,?)", (
                (num, name, int(parts or 0), short(img))
                for num, name, parts, img in self.rows(folder, "minifigs", "fig_num", "name", "num_parts", "img_url")))
            # Plusieurs éléments pour la même pièce et la même couleur : le plus récent.
            db.executemany("INSERT INTO elements VALUES(?,?,?) ON CONFLICT(part,color) DO UPDATE SET id=MAX(id,excluded.id)", (
                (num, int(color), int(key))
                for key, num, color in self.rows(folder, "elements", "element_id", "part_num", "color_id") if key.isdigit()))
            for table, name, column in (("figs", "inventory_minifigs", "fig_num"), ("subsets", "inventory_sets", "set_num")):
                db.executemany("INSERT INTO %s VALUES(?,?,?)" % table, (
                    (int(key), num, int(quantity))
                    for key, num, quantity in self.rows(folder, name, "inventory_id", column, "quantity") if int(key) in kept))
            lines = self.rows(folder, "inventory_parts", "inventory_id", "part_num", "color_id", "quantity", "is_spare", "img_url")
            found = 0
            for key, group in itertools.groupby(lines, key=lambda line: line[0]):
                if int(key) not in kept:
                    continue
                packed = [[num, int(color), int(quantity), int(spare.lower() in ("true", "t")), short(img)]
                          for _, num, color, quantity, spare, img in group]
                db.execute("INSERT INTO lists VALUES(?,?)", (int(key), zlib.compress(json.dumps(packed).encode())))
                found += 1
            if not found:
                raise ValueError("fichier vide")
            db.executescript("CREATE INDEX lists_key ON lists(inventory);CREATE INDEX figs_key ON figs(inventory);"
                             "CREATE INDEX subsets_key ON subsets(inventory);")
            db.commit()

    def of(self, num):
        """Contenu d'un set ou d'une figurine ; None si Rebrickable n'en a pas la liste."""
        with closing(self.connect()) as db:
            entry = db.execute("SELECT id FROM inventories WHERE num=?", (num,)).fetchone()
            if not entry:
                return None
            rows = [row for packed in db.execute("SELECT rows FROM lists WHERE inventory=?", (entry["id"],))
                    for row in json.loads(zlib.decompress(packed["rows"]))]
            names, wanted = {}, sorted({row[0] for row in rows})
            for start in range(0, len(wanted), 500):
                block = wanted[start:start + 500]
                names.update(tuple(r) for r in db.execute(
                    "SELECT num,name FROM parts WHERE num IN (%s)" % ",".join("?" * len(block)), block))
            colors = {r["id"]: r for r in db.execute("SELECT * FROM colors")}
            known = db.execute("PRAGMA user_version").fetchone()[0] >= 2
            parts = []
            for part, color, quantity, spare, img in rows:
                tone = colors.get(color)
                element = known and db.execute("SELECT id FROM elements WHERE part=? AND color=?", (part, color)).fetchone()
                parts.append({"shop": shop_code(part, names.get(part, ""), element and element["id"], img), "num": part, "name": names.get(part, part), "quantity": quantity, "spare": bool(spare), "img": img,
                              "color": tone["name"] if tone else "", "rgb": tone["rgb"] if tone else ""})
            figs = [dict(r) for r in db.execute(
                "SELECT f.num,f.quantity,m.name,m.parts,m.img FROM figs f JOIN minifigs m ON m.num=f.num WHERE f.inventory=?", (entry["id"],))]
            subsets = [dict(r) for r in db.execute("SELECT num,quantity FROM subsets WHERE inventory=?", (entry["id"],))]
        if not (parts or figs or subsets):
            return None
        return {"parts": parts, "figs": figs, "subsets": subsets}

    def fig(self, num):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM minifigs WHERE num=?", (num,)).fetchone()
            return dict(row) if row else None
