"""Mises à jour de l'application par le Centre de paquets de DSM.

Un paquet ne peut pas s'installer lui-même. L'application sert donc de source au Centre de paquets
(http://127.0.0.1:8380/paquets) et lui transmet la dernière version publiée sur GitHub. GitHub seul ne
suffit pas : DSM interroge parfois ses sources en POST, ce qu'un hébergement de fichiers refuse.
Même méthode que l'application MakerDesk (Hillman35/suivi-filament).
"""
import json
import logging
import os
import re
import threading
import time
import urllib.request

REPO = "Hillman35/Inventaire-Lego-"
BASE = os.environ.get("INVLEGO_UPDATE_URL", "https://raw.githubusercontent.com/%s/main/paquets/" % REPO)
# L'adresse précédente garde ses fichiers en mémoire cinq minutes. Celle-ci voit une version dès sa publication,
# mais GitHub la limite à 60 demandes par heure : elle ne sert que pour « Vérifier maintenant ».
DIRECT = os.environ.get("INVLEGO_UPDATE_DIRECT", "" if "INVLEGO_UPDATE_URL" in os.environ
                        else "https://api.github.com/repos/%s/contents/paquets/index.json?ref=main" % REPO)
FRESH = 60
PERIOD = 6 * 3600
PATIENCE = 2  # secondes : DSM refuse une source qui tarde à répondre

log = logging.getLogger("inventaire.update")


def number(version):
    return tuple(int(n) for n in re.findall(r"\d+", version))


def entry_of(data, base):
    name = data["file"]
    if not re.fullmatch(r"inventaire-lego-[0-9.\-]+-noarch\.spk", name) or not re.fullmatch(r"[0-9a-f]{32}", data["md5"]) \
            or not re.fullmatch(r"\d+(\.\d+)*-\d+", data["version"]):
        raise ValueError("fiche de mise à jour invalide")
    return {"version": data["version"], "link": base + name, "md5": data["md5"], "size": int(data["size"]),
            "changelog": str(data.get("changelog", ""))}


class Updates:
    def __init__(self, installed, base=BASE, direct=DIRECT):
        self.installed = installed
        self.base = base
        self.direct = direct
        self.lock = threading.Lock()
        self.entry = None
        self.checked = 0
        self.error = ""

    def read(self, url):
        request = urllib.request.Request(url, headers={"User-Agent": "InventaireLego", "Accept": "application/vnd.github.raw+json"})
        with urllib.request.urlopen(request, timeout=15) as answer:
            return entry_of(json.loads(answer.read(65536).decode("utf-8")), self.base)

    def published(self, force):
        if force and self.direct:
            try:
                return self.read(self.direct)
            except Exception as exc:
                log.info("Vérification directe : %s", exc)
        found = self.read(self.base + "index.json")
        # Une copie gardée en mémoire par GitHub ne fait pas oublier une version déjà vue.
        return self.entry if self.entry and number(self.entry["version"]) > number(found["version"]) else found

    def latest(self, force=False):
        """Dernière version publiée. En cas de panne, garde la réponse précédente."""
        with self.lock:
            if force or not self.checked or time.time() - self.checked > FRESH:
                try:
                    self.entry = self.published(force)
                    self.error = ""
                except Exception as exc:
                    log.warning("Mises à jour : %s", exc)
                    self.error = "Le NAS n'a pas pu consulter les mises à jour sur GitHub."
                self.checked = time.time()
            return self.entry

    def newer(self):
        return bool(self.entry and number(self.entry["version"]) > number(self.installed))

    def waiting(self):
        """Version à installer, sans attendre GitHub : la vérification se fait en arrière-plan."""
        if time.time() - self.checked > PERIOD and not self.lock.locked():
            threading.Thread(target=self.latest, daemon=True).start()
        return self.entry["version"] if self.newer() else ""

    def view(self, force=False):
        entry = self.latest(force) or {}
        return {"installed": self.installed, "latest": entry.get("version", ""), "changelog": entry.get("changelog", ""),
                "link": entry.get("link", ""), "available": self.newer(), "error": self.error,
                "checked_at": int(self.checked)}

    def feed(self):
        """Réponse au Centre de paquets ; si GitHub tarde, la dernière fiche connue."""
        worker = threading.Thread(target=self.latest, daemon=True)
        worker.start()
        worker.join(PATIENCE)
        entry = self.entry
        if not entry:
            return {"packages": []}
        icons = [self.base + "icone-72.png", self.base + "icone-256.png"]
        return {"packages": [{
            "package": "inventaire-lego", "version": entry["version"], "dname": "Inventaire LEGO",
            "desc": "Inventaire des sets LEGO de la famille, avec scan des codes-barres.",
            "link": entry["link"], "md5": entry["md5"], "size": entry["size"], "changelog": entry["changelog"],
            "thumbnail": icons, "thumbnail_retina": [icons[1]] * 2, "snapshot": [],
            "maintainer": "Hillman", "maintainer_url": "https://github.com/" + REPO,
            "price": 0, "download_count": 0, "recent_download_count": 0,
            "qinst": True, "qupgrade": True, "qstart": True, "deppkgs": None, "conflictpkgs": None, "depsers": None,
        }]}
