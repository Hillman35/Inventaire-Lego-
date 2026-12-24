"""Bases de codes-barres copiées d'avance sur le NAS, en plus de la recherche en ligne au moment du scan."""
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

OPF_SEARCH = os.environ.get("INVLEGO_OPF_SEARCH", "https://world.openproductsfacts.org/api/v2/search")
BRICKSET = os.environ.get("INVLEGO_BRICKSET_URL", "https://brickset.com/api/v3.asmx")
FIRST_YEAR = 1985   # avant, les boîtes n'ont presque jamais de code-barres
PAGE = 500

log = logging.getLogger("inventaire.sources")


class SourceError(Exception):
    pass


def brickset(method, **fields):
    request = urllib.request.Request(BRICKSET + "/" + method, data=urllib.parse.urlencode(fields).encode(),
                                     headers={"User-Agent": "InventaireLego"})
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            raw = answer.read(64 << 20)
    except urllib.error.HTTPError as error:
        raw = error.read(65536)
    except OSError as error:
        raise SourceError("Brickset est injoignable (%s)." % (getattr(error, "reason", None) or error))
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise SourceError("Réponse illisible de Brickset.")
    if not isinstance(data, dict) or data.get("status") != "success":
        message = str((data.get("message") if isinstance(data, dict) else "") or "erreur inconnue")
        if "limit" in message.lower():
            raise SourceError("Limite quotidienne de Brickset atteinte. La suite sera lue au prochain scan.")
        if "key" in message.lower():
            raise SourceError("Brickset refuse cette clé.")
        raise SourceError("Brickset : " + message[:200])
    return data


def barcodes_of(entry):
    codes = entry.get("barcode") or entry.get("barcodes") or {}
    num = "%s-%s" % (entry.get("number"), entry.get("numberVariant") or 1)
    return [(str(codes[k]), num) for k in ("EAN", "UPC") if codes.get(k)]


class Barcodes:
    """Chaque source garde son état dans les réglages : date, erreur, avancement."""

    def __init__(self, store, settings, normalize, identify):
        self.store = store
        self.get, self.put = settings
        self.normalize = normalize      # code lu -> code rangé
        self.identify = identify        # (base, titre) -> numéro de set certain, ou ""
        self.lock = threading.Lock()
        self.running = ""

    def status(self, db):
        counts = dict(db.execute("SELECT source,COUNT(*) FROM barcodes GROUP BY source").fetchall())
        return {
            "running": self.running,
            "mine": counts.get("moi", 0),
            "sources": {name: {"count": counts.get(name, 0), "at": int(self.get(db, name + "_at", "0")),
                               "error": self.get(db, name + "_error")} for name in ("brickset", "opf")},
            "brickset_key": bool(self.get(db, "brickset_key")),
        }

    def start(self, names):
        with self.lock:
            if self.running:
                return False
            self.running = names[0] if names else ""
        if names:
            threading.Thread(target=self.run, args=(names,), daemon=True).start()
        return bool(names)

    def run(self, names):
        try:
            for name in names:
                self.running = name
                error = ""
                try:
                    getattr(self, "scan_" + name)()
                except SourceError as exc:
                    error = str(exc)
                except Exception as exc:
                    log.exception("Scan de %s", name)
                    error = "Le scan a échoué (%s)." % (getattr(exc, "reason", None) or exc)
                with self.store.write_lock, self.store.connect() as db:
                    self.put(db, name + "_error", error)
                    if not error:
                        self.put(db, name + "_at", int(time.time()))
        finally:
            self.running = ""

    def save(self, db, source, pairs):
        """Une association faite à la main n'est jamais remplacée."""
        now = int(time.time())
        db.executemany(
            "INSERT INTO barcodes(code,set_num,created_at,source) SELECT ?,set_num,?,? FROM sets WHERE set_num=? "
            "ON CONFLICT(code) DO UPDATE SET set_num=excluded.set_num,source=excluded.source "
            "WHERE barcodes.source=excluded.source OR barcodes.source='opf'",
            [(self.normalize(code), now, source, num) for code, num in pairs])

    def scan_opf(self):
        found, page, pages = [], 1, 1
        while page <= min(pages, 50):
            url = OPF_SEARCH + "?" + urllib.parse.urlencode({
                "brands_tags": "lego", "fields": "code,product_name,brands", "page_size": 100, "page": page})
            request = urllib.request.Request(url, headers={"User-Agent": "InventaireLego"})
            with urllib.request.urlopen(request, timeout=40) as answer:
                data = json.loads(answer.read(16 << 20).decode("utf-8"))
            products = data.get("products") or []
            found += products
            pages = -(-int(data.get("count") or 0) // 100)
            if not products:
                break
            page += 1
            if page <= pages:
                time.sleep(6)   # base bénévole : dix recherches par minute au plus
        with self.store.write_lock, self.store.connect() as db:
            pairs = [(str(p.get("code") or ""), self.identify(db, "LEGO " + str(p.get("product_name") or ""))) for p in found]
            self.save(db, "opf", [(code, num) for code, num in pairs if code and num])

    def scan_brickset(self):
        with self.store.connect() as db:
            key = self.get(db, "brickset_key")
            last = self.get(db, "brickset_full_at")
            done = [y for y in self.get(db, "brickset_years").split(",") if y]
            newest = db.execute("SELECT MAX(year) FROM sets").fetchone()[0] or 0
        if not key:
            raise SourceError("Ajoute d'abord ta clé Brickset.")
        if not newest:
            raise SourceError("Le catalogue doit être téléchargé avant.")
        started = time.strftime("%Y-%m-%d")
        if last:
            # Première copie déjà complète : seules les fiches modifiées depuis sont relues.
            self.pages(key, {"updatedSince": last})
        else:
            years = [str(y) for y in range(newest, FIRST_YEAR - 1, -1) if str(y) not in done]
            for start in range(0, len(years), 5):
                block = years[start:start + 5]
                self.pages(key, {"year": ",".join(block)})
                done += block
                with self.store.write_lock, self.store.connect() as db:
                    self.put(db, "brickset_years", ",".join(done))
        with self.store.write_lock, self.store.connect() as db:
            self.put(db, "brickset_full_at", started)

    def pages(self, key, wanted):
        page, seen = 1, 0
        while True:
            data = brickset("getSets", apiKey=key, userHash="",
                            params=json.dumps(dict(wanted, pageSize=PAGE, pageNumber=page)))
            sets = data.get("sets") or []
            with self.store.write_lock, self.store.connect() as db:
                self.save(db, "brickset", [pair for entry in sets for pair in barcodes_of(entry)])
            seen += len(sets)
            if not sets or seen >= int(data.get("matches") or 0):
                return
            page += 1
