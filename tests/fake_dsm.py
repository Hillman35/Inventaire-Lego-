"""Faux DSM : sert le dossier « ui » du paquet, lance api.cgi et répond pour les sessions.

python3 tests/fake_dsm.py PORT DOSSIER_DU_PAQUET   (qui contient target/ et var/)
"""
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PREFIX = "/webman/3rdparty/inventaire-lego/"
# Politique proche de celle de DSM : pas d'image venue d'un autre site.
CSP = "default-src 'self' 'unsafe-eval' data: blob:; script-src 'self' 'unsafe-eval' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:"
DESKTOP = """<body style="margin:0"><div id="w" style="height:100vh"></div><script>
window.SYNO={SDS:{Session:{SynoToken:"jeton"}}};
var defs={};window.Ext={ns:function(n){n.split(".").reduce(function(o,k){return o[k]=o[k]||{}},window)},define:function(n,d){defs[n]=d},
apply:function(a,b){for(var k in b)a[k]=b[k];return a},Panel:function(c){this.html=c.html}};</script>
<script src="/webman/3rdparty/inventaire-lego/InventaireLego.js"></script><script>
defs["SYNO.SDS.InventaireLego.AppWindow"].constructor.call({callParent:function(a){document.getElementById("w").innerHTML=a[0].items[0].html}});
</script>"""


class Dsm(BaseHTTPRequestHandler):
    package = ""
    feeds = []

    def log_message(self, *args):
        pass

    def signed_in(self):
        return "id=bonne" in (self.headers.get("Cookie") or "")

    def do_POST(self):
        self.do_GET()

    def do_PUT(self):
        self.reply(b"<html>DSM</html>", "text/html", 405)

    do_DELETE = do_PUT

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/":
            return self.reply(DESKTOP.encode(), "text/html")
        if url.path == "/webman/login.cgi":
            return self.reply(json.dumps({"SynoToken": "jeton"} if self.signed_in() else {}).encode())
        if url.path == "/webapi/entry.cgi":
            if self.command == "POST":
                return self.package_center()
            good = self.signed_in() and "SynoToken=jeton" in url.query
            return self.reply(json.dumps({"success": True, "data": {"Session": {"user": "hillman"} if good else {}}}).encode())
        if url.path == PREFIX + "api.cgi":
            return self.cgi(url.query)
        name = url.path[len(PREFIX):] if url.path.startswith(PREFIX) else ""
        path = os.path.join(self.package, "target", "ui", name)
        if not name or ".." in name or not os.path.isfile(path):
            return self.reply(b"<html>DSM 404</html>", "text/html", 404)
        kind = {"html": "text/html", "js": "text/javascript", "css": "text/css"}.get(name.rsplit(".", 1)[-1], "application/octet-stream")
        with open(path, "rb") as handle:
            self.reply(handle.read(), kind)

    def package_center(self):
        """Centre de paquets : la source n'est lue qu'une fois ajoutée."""
        form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        data = {}
        if form["method"] == "add":
            Dsm.feeds.append(json.loads(json.loads(form["list"])))
        elif form["api"].endswith("Feed"):
            data = {"items": Dsm.feeds}
        elif Dsm.feeds:
            with urllib.request.urlopen(urllib.request.Request(Dsm.feeds[0]["feed"], data=b"x=1")) as answer:
                data = json.loads(answer.read())
        self.reply(json.dumps({"success": self.headers.get("X-SYNO-TOKEN") == "jeton", "data": data}).encode())

    def cgi(self, query):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        env = {"PATH": os.environ["PATH"], "INVLEGO_PKG": self.package, "REQUEST_METHOD": self.command, "QUERY_STRING": query,
               "CONTENT_LENGTH": str(len(body)), "CONTENT_TYPE": self.headers.get("Content-Type") or "",
               "REMOTE_ADDR": self.client_address[0], "SERVER_PORT": str(self.server.server_port)}
        for key, value in self.headers.items():
            env["HTTP_" + key.upper().replace("-", "_")] = value
        done = subprocess.run([os.path.join(self.package, "target", "ui", "api.cgi")], input=body, env=env, stdout=subprocess.PIPE)
        head, _, data = done.stdout.partition(b"\r\n\r\n")
        headers = [line.split(": ", 1) for line in head.decode("latin-1").split("\r\n") if not line.startswith("Status")]
        self.reply(data, None, 200, headers)

    def reply(self, data, kind="application/json", status=200, headers=()):
        self.send_response(status)
        for key, value in ([("Content-Type", kind)] if kind else []) + list(headers):
            self.send_header(key, value)
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    Dsm.package = sys.argv[2]
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Dsm).serve_forever()
