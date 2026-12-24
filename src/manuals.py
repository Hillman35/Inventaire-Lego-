"""Notices de montage : trouve les PDF sur la page LEGO d'un set."""
import html
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PAGE = os.environ.get("INVLEGO_MANUALS_URL", "https://www.lego.com/fr-fr/service/building-instructions/")
PDF_HOST = r"https://[a-z0-9.-]+\.lego\.com/"
KEEP = 86400
CARD = re.compile(r'<h3[^>]*>([^<]*)</h3>(?:(?!<h3).)*?<a\b([^>]*data-test="bi-card-link"[^>]*)>', re.S)


class ManualError(Exception):
    pass


def fetch(url, timeout, method="GET"):
    # Les adresses LEGO contiennent parfois des espaces.
    url = urllib.parse.quote(url, safe="%/:?&=+,;@~()")
    return urllib.request.urlopen(urllib.request.Request(url, method=method, headers={"User-Agent": "InventaireLego"}),
                                  timeout=timeout)


def booklets_in(page):
    found = []
    for title, link in CARD.findall(page):
        address = re.search(r'href="([^"]+)"', link)
        address = html.unescape(address.group(1)) if address else ""
        if re.match(PDF_HOST, address) and urllib.parse.urlsplit(address).path.lower().endswith(".pdf") \
                and address not in [b["url"] for b in found]:
            found.append({"title": html.unescape(title).strip(), "url": address})
    return found


class Manuals:
    def __init__(self):
        self.known = {}
        self.lock = threading.Lock()

    def booklets(self, set_num):
        """Livrets d'un set : [{title, url, size}], vide si LEGO n'en propose pas."""
        number = set_num.split("-")[0]
        if not re.fullmatch(r"\d{3,7}", number):
            return []
        with self.lock:
            kept = self.known.get(number)
        if kept and time.time() - kept[0] < KEEP:
            return kept[1]
        try:
            with fetch(PAGE + number, 25) as answer:
                page = answer.read(16 << 20).decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise ManualError("Le site LEGO refuse la demande (%d)." % error.code)
            page = ""
        except OSError:
            raise ManualError("Le site LEGO ne répond pas.")
        found = []
        for booklet in booklets_in(page):
            try:
                with fetch(booklet["url"], 15, "HEAD") as answer:
                    booklet["size"] = int(answer.headers.get("Content-Length") or 0)
                found.append(booklet)
            except (OSError, ValueError):
                raise ManualError("Le PDF de la notice ne répond pas chez LEGO.")
        with self.lock:
            self.known[number] = (time.time(), found)
        return found

    def open(self, set_num, index):
        booklets = self.booklets(set_num)
        if not 0 <= index < len(booklets):
            raise ManualError("Cette notice n'existe pas.")
        try:
            return fetch(booklets[index]["url"], 40), len(booklets)
        except OSError:
            raise ManualError("Le PDF de la notice ne répond pas chez LEGO.")
