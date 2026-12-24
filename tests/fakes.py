"""Faux services en ligne (catalogue et codes-barres) pour les tests."""
import gzip
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

THEMES = "id,name,parent_id\n158,Star Wars,\n171,Ultimate Collector Series,158\n1,Technic,\n673,Harry Potter,\n246,Icons,\n"
SETS = """set_num,name,year,theme_id,num_parts,img_url
75192-1,Millennium Falcon,2017,171,7541,https://cdn.rebrickable.com/media/sets/75192-1.jpg
75185-1,Tracker I,2017,158,557,https://cdn.rebrickable.com/media/sets/75185-1.jpg
42049-1,Mine Loader,2016,1,476,https://cdn.rebrickable.com/media/sets/42049-1.jpg
42083-1,Bugatti Chiron,2018,1,3599,https://cdn.rebrickable.com/media/sets/42083-1.jpg
71043-1,Hogwarts Castle,2018,673,6020,https://cdn.rebrickable.com/media/sets/71043-1.jpg
10294-1,Titanic,2021,246,9092,https://cdn.rebrickable.com/media/sets/10294-1.jpg
2017-1,"Basic ""Set"", Blue",1980,1,20,
"""
PRODUCTS = {
    "5702015868563": "75185 - Tracker 1",
    "5702015591973": "LEGO Technic 42049 Mine Loader 2017",
    "5702010000000": "LEGO 71043 et 10294",
}


class Fake(BaseHTTPRequestHandler):
    down = False

    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        if Fake.down:
            return self.reply(b"", 503)
        if path == "/cat/themes.csv.gz":
            return self.reply(gzip.compress(THEMES.encode()))
        if path == "/cat/sets.csv.gz":
            return self.reply(gzip.compress(SETS.encode()))
        if path == "/upc":
            code = self.path.split("upc=")[1]
            if code == "4290000000000":
                return self.reply(b"{}", 429)
            title = PRODUCTS.get(code)
            return self.reply(json.dumps({"items": [{"brand": "LEGO", "title": title}] if title else []}).encode())
        self.reply(b'{"status":0}', 404)

    def reply(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start(port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    import sys
    start(int(sys.argv[1]))
    threading.Event().wait()
