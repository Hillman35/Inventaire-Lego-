"""Passerelle lancée par le serveur web de DSM : /webman/3rdparty/inventaire-lego/api.cgi?p=/api/…

Vérifie la session DSM, puis transmet au serveur local. C'est ce qui rend l'application joignable
par QuickConnect, qui ne relaie que l'adresse de DSM. La réponse est toujours en HTTP 200, car DSM
remplace les pages d'erreur par les siennes : l'erreur est dans le JSON.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

BACKEND = os.environ.get("INVLEGO_BACKEND", "http://127.0.0.1:8380")
FOLDER = "/webman/3rdparty/inventaire-lego/"
AUTHENTICATE = "/usr/syno/synoman/webman/modules/authenticate.cgi"
METHODS = {"GET": ("GET",), "POST": ("POST", "PUT", "DELETE")}
MAX_BODY = 8 * 1024 * 1024


def reply(body, headers=()):
    lines = [("Status", "200 OK"), ("X-Content-Type-Options", "nosniff")] + list(headers)
    head = "".join("%s: %s\r\n" % line for line in lines) + "\r\n"
    sys.stdout.buffer.write(head.encode("latin-1", "ignore") + body)
    sys.stdout.buffer.flush()


def fail(status, message, **more):
    more.update({"_status": status, "error": message})
    reply(json.dumps(more).encode(), [("Content-Type", "application/json"), ("Cache-Control", "no-store")])
    sys.exit(0)


def call(path, method="GET", body=None, headers=None):
    request = urllib.request.Request(BACKEND + path, data=body, method=method, headers=dict(headers or {}))
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=55)


def dsm_authenticate():
    """Second avis, par l'outil de DSM : selon les versions, il refuse des sessions valables."""
    env = {k: v for k, v in os.environ.items() if k not in ("CONTENT_LENGTH", "CONTENT_TYPE")}
    env["REQUEST_METHOD"] = "GET"
    try:
        done = subprocess.run([AUTHENTICATE], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    user = done.stdout.decode("utf-8", "replace").strip()
    return user if done.returncode == 0 and len(user) < 128 and not set(user) & set("<>{}\r\n") else ""


def main():
    env = os.environ
    query = dict(urllib.parse.parse_qsl(env.get("QUERY_STRING", ""), keep_blank_values=True))
    target = query.get("p", "")
    via = env.get("REQUEST_METHOD", "GET")
    method = query.get("m") or via
    if not re.fullmatch(r"/api/[a-z0-9./-]+(\?[!-~]*)?", target) or ".." in target.split("?")[0]:
        fail(404, "Adresse inconnue.")
    if method not in METHODS.get(via, ()):
        fail(405, "Méthode refusée.")
    if env.get("HTTP_SEC_FETCH_SITE", "same-origin") in ("cross-site", "same-site"):
        fail(403, "Requête venue d'un autre site.")
    cookie = env.get("HTTP_COOKIE", "")
    headers = {"X-Requested-With": "inventaire", "Content-Type": "application/json"}
    try:
        question = {"cookie": cookie, "token": query.get("SynoToken") or env.get("HTTP_X_SYNO_TOKEN", ""),
                    "ip": env.get("HTTP_X_FORWARDED_FOR") or env.get("REMOTE_ADDR", ""),
                    "port": env.get("SERVER_PORT", "")}
        with call("/dsm-check", "POST", json.dumps(question).encode(), headers) as answer:
            session = json.loads(answer.read())
        if not session.get("user") and not (cookie and dsm_authenticate()):
            fail(401, "Session DSM refusée (%s)." % session.get("reason"), dsm=True)

        body = None
        if method != "GET":
            # Un formulaire posté depuis un autre site ne peut pas annoncer du JSON.
            if not env.get("CONTENT_TYPE", "").startswith("application/json"):
                fail(415, "Requête refusée.")
            length = int(env.get("CONTENT_LENGTH") or 0)
            if not 0 <= length <= MAX_BODY:
                fail(413, "Fichier trop volumineux.")
            body = sys.stdin.buffer.read(length)
        own = re.search(r"(?:^|;\s*)(invlego=[\w-]+)", cookie)
        if own:
            headers["Cookie"] = own.group(1)
        if env.get("HTTPS", "").lower() == "on":
            headers["X-Forwarded-Proto"] = "https"
        with call(target, method, body, headers) as answer:
            passed = [(k, answer.headers[k]) for k in ("Content-Type", "Content-Disposition", "Cache-Control", "Content-Length")
                      if answer.headers[k]]
            if answer.headers["Set-Cookie"]:
                passed.append(("Set-Cookie", answer.headers["Set-Cookie"].replace("Path=/;", "Path=%s;" % FOLDER)))
            reply(b"", passed)
            try:
                shutil.copyfileobj(answer, sys.stdout.buffer, 1 << 18)   # une notice peut peser des centaines de Mo
                sys.stdout.buffer.flush()
            except OSError:
                os._exit(1)     # l'en-tête est parti : couper, plutôt qu'ajouter une erreur au fichier
    except urllib.error.HTTPError as error:
        try:
            message = json.loads(error.read()).get("error")
        except (ValueError, AttributeError):
            message = "Erreur %d." % error.code
        fail(error.code, message)
    except (OSError, ValueError):
        fail(502, "L'application est arrêtée. Démarre « Inventaire LEGO » dans le Centre de paquets.")


if __name__ == "__main__":
    main()
