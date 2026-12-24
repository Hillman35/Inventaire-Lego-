"""Faux services en ligne (catalogue et codes-barres) pour les tests."""
import gzip
import json
import threading
import urllib.parse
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
IMG = "https://cdn.rebrickable.com/media/"
PIECES = {
    "inventories": "id,version,set_num\n1,1,75192-1\n2,2,75192-1\n3,1,fig-000001\n4,1,42083-1\n5,1,2017-1\n",
    "colors": "id,name,rgb,is_trans\n0,Black,05131D,False\n4,Red,C91A09,False\n77,Very Rare,123456,False\n",
    "parts": "part_num,name,part_cat_id,part_material\n3001,\"Brick 2 x 4\",1,Plastic\n3626,Head,1,Plastic\n",
    "minifigs": "fig_num,name,num_parts,img_url\nfig-000001,Han Solo,4," + IMG + "sets/fig-000001/1.jpg\n",
    "inventory_minifigs": "inventory_id,fig_num,quantity\n1,fig-000001,9\n2,fig-000001,1\n",
    "inventory_sets": "inventory_id,set_num,quantity\n4,75185-1,2\n",
    "elements": "element_id,part_num,color_id,design_id\n300121,3001,4,\n4100000,3001,4,\n300126,3001,0,\n",
    "part_relationships": "rel_type,child_part_num,parent_part_num\nM,3001a,3001\nM,3001old,3001a\nP,3001pr1,3001\n",
    "inventory_parts": "inventory_id,part_num,color_id,quantity,is_spare,img_url\n1,3001,0,99,False,\n"
                       "2,3001,0,7,False," + IMG + "parts/elements/300126.jpg\n2,3001,4,3,False,\n2,3001,4,1,True,\n"
                       "2,9999,77,1,False,https://ailleurs.example/x.jpg\n3,3626,4,4,False,\n",
}
PRODUCTS = {
    "5702015868563": "75185 - Tracker 1",
    "5702015591973": "LEGO Technic 42049 Mine Loader 2017",
    "5702010000000": "LEGO 71043 et 10294",
}


class Fake(BaseHTTPRequestHandler):
    down = False
    limit = False
    asked = []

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
        if path.startswith("/cat/") and path[5:-7] in PIECES:
            return self.reply(gzip.compress(PIECES[path[5:-7]].encode()))
        if path.startswith("/rb/"):
            if self.headers.get("Authorization") != "key bonne-cle":
                return self.reply(b'{"detail":"Invalid token."}', 401)
            Fake.asked.append(self.path)
            if path == "/rb/parts/":
                return self.reply(json.dumps({"next": None, "results": [
                    {"part_num": "3001pr1", "name": "x", "external_ids": {"BrickLink": ["3001pb01"]}}, {"part_num": "3626", "external_ids": {}}]}).encode())
            if path == "/rb/sets/75192-1/alternates/":
                number = int(self.path.split("page=")[1].split("&")[0])
                return self.reply(json.dumps({"next": "suite" if number == 1 else None, "results": [
                    {"set_num": "MOC-%d" % number, "name": "Vaisseau %d" % number, "designer_name": "Ada", "num_parts": 9,
                     "moc_url": "https://rebrickable.com/mocs/MOC-%d/Ada/vaisseau/" % number, "moc_img_url": IMG + "mocs/moc-%d.jpg" % number}]}).encode())
            return self.reply(b'{"results":[]}', 200 if path == "/rb/colors/" else 404)
        if path == "/upc":
            code = self.path.split("upc=")[1]
            if code == "4290000000000":
                return self.reply(b"{}", 429)
            title = PRODUCTS.get(code)
            return self.reply(json.dumps({"items": [{"brand": "LEGO", "title": title}] if title else []}).encode())
        if path == "/opfs":
            return self.reply(json.dumps({"count": 3, "products": [
                {"code": "5702014800001", "product_name": "Technic 42083 Bugatti Chiron"},
                {"code": "5702014800002", "product_name": "Gobelet"},
                {"code": "0673419280000", "product_name": "LEGO 75185 Tracker I"}]}).encode())
        if path == "/maj/index.json":
            return self.reply(json.dumps({"version": "9.0.0-0099", "file": "inventaire-lego-9.0.0-0099-noarch.spk",
                                          "md5": "0" * 32, "size": 5, "changelog": "Essai"}).encode())
        if path.startswith("/bi/"):
            number = path[4:]
            here = "http://127.0.0.1:%d/pdf/%s/" % (self.server.server_port, number)
            count = {"75192": 2, "42083": 1}.get(number, 0)
            cards = "".join('<h3 id="%d" class="x">Notice &amp; livret (%d/%d)</h3></div><a href="%s%d.pdf" data-test="bi-card-link" class="y">T</a>'
                            % (i, i, count, here, i) for i in range(1, count + 1))
            return self.reply(("<html><h3>Autre</h3>" + cards + '<a href="' + here + 'rse.pdf">RSE</a>').encode())
        if path.startswith("/pdf/"):
            return self.reply(b"%PDF-" + path.encode() * 100000)
        self.reply(b'{"status":0}', 404)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        """Brickset : trois sets par page de deux, puis la limite quotidienne si « limit »."""
        fields = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        if fields["apiKey"] != "bonne-cle":
            return self.reply(b'{"status":"error","message":"Invalid API key"}')
        if self.path.endswith("/checkKey"):
            return self.reply(b'{"status":"success"}')
        wanted = json.loads(fields["params"])
        Fake.asked.append(wanted)
        if Fake.limit:
            return self.reply(b'{"status":"error","message":"API limit exceeded"}')
        sets = [{"number": n, "numberVariant": 1, "barcode": {"EAN": e, "UPC": u}} for n, y, e, u in (
            ("75192", 2017, "5702015869935", "673419267496"), ("75185", 2017, "5702015868563", ""), ("71043", 2018, "5702016110388", ""))
            if "year" not in wanted or str(y) in wanted["year"].split(",")]
        page = wanted["pageNumber"] - 1
        self.reply(json.dumps({"status": "success", "matches": len(sets), "sets": sets[page * 2:page * 2 + 2]}).encode())

    def reply(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)


def start(port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    import sys
    start(int(sys.argv[1]))
    threading.Event().wait()
