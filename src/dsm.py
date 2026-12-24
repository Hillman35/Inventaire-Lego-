"""Demande à DSM à qui appartient une session de navigateur.

DSM ne protège pas les pages des paquets tiers : c'est à nous de vérifier. Même méthode que
l'application MakerDesk (Hillman35/suivi-filament), déjà utilisée par QuickConnect.
"""
import hashlib
import json
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

URLS = ("https://127.0.0.1:5001", "http://127.0.0.1:5000")
TTL = 600


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def opener():
    # Boucle locale uniquement : le certificat de DSM n'y est pas valable pour 127.0.0.1.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
                                       urllib.request.HTTPSHandler(context=context))


def user_of(payload):
    """Nom de l'utilisateur, ou rien : DSM répond aussi « success », sans nom, à un inconnu."""
    data = payload.get("data") if isinstance(payload, dict) and payload.get("success") is True else None
    session = data.get("Session") if isinstance(data, dict) else None
    name = session.get("user") if isinstance(session, dict) else None
    return name.strip() if isinstance(name, str) else ""


class Sessions:
    def __init__(self, urls=URLS):
        self.urls = urls
        self.known = {}
        self.lock = threading.Lock()

    def check(self, cookie, token, client_ip, port=0):
        """(utilisateur, raison du refus)"""
        if not cookie:
            return "", "aucune session"
        key = hashlib.sha256(("%s\0%s" % (cookie, token)).encode()).hexdigest()
        now = time.monotonic()
        with self.lock:
            self.known = {k: v for k, v in self.known.items() if v[1] > now}
            if key in self.known:
                return self.known[key][0], ""
        user, reason = self.ask(cookie, token, client_ip, port)
        if user:
            with self.lock:
                self.known[key] = (user, time.monotonic() + TTL)
        return user, reason

    def ask(self, cookie, token, client_ip, port):
        params = {"api": "SYNO.Core.Desktop.Initdata", "version": "1", "method": "get"}
        headers = {"Cookie": cookie, "Accept": "application/json"}
        if token:
            params["SynoToken"] = headers["X-SYNO-TOKEN"] = token
        if client_ip:
            headers["X-Forwarded-For"] = headers["X-Real-IP"] = client_ip
        urls = list(self.urls)
        if port:  # DSM peut utiliser d'autres ports que 5000 et 5001
            urls += [u % port for u in ("https://127.0.0.1:%d", "http://127.0.0.1:%d") if u % port not in urls]
        reason = "DSM injoignable"
        for base in urls:
            try:
                request = urllib.request.Request(
                    base + "/webapi/entry.cgi?" + urllib.parse.urlencode(params), headers=headers)
                with opener().open(request, timeout=8) as answer:
                    payload = json.loads(answer.read(4 << 20).decode("utf-8", "replace"))
            except urllib.error.HTTPError as error:
                reason = "DSM http %d" % error.code
                continue
            except (OSError, ValueError) as error:
                reason = "DSM " + type(error).__name__
                continue
            user = user_of(payload)
            if user:
                return user, ""
            code = (payload.get("error") or {}).get("code") if isinstance(payload, dict) else None
            return "", "DSM erreur %s" % code if code else "session sans utilisateur"
        return "", reason
