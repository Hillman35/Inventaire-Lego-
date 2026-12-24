"""python3 -m unittest discover tests"""
import base64
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "src")]
import fake_dsm  # noqa: E402
import fakes  # noqa: E402
import server  # noqa: E402


class AppTest(unittest.TestCase):
    def setUp(self):
        fakes.Fake.down = False
        self.fake = fakes.start()
        base = "http://127.0.0.1:%d" % self.fake.server_port
        server.CATALOG_URL, server.UPC_URL, server.OPF_URL = base + "/cat", base + "/upc", base + "/opf"
        server.sources.OPF_SEARCH, server.sources.BRICKSET = base + "/opfs", base + "/bs"
        server.mocs.API, server.mocs.PAUSE = base + "/rb", 0
        fakes.Fake.limit, fakes.Fake.asked = False, []
        self.base = base
        server.manuals.PAGE, server.manuals.PDF_HOST = base + "/bi/", re.escape(base + "/")
        self.tmp = tempfile.TemporaryDirectory()
        store = server.Store(os.path.join(self.tmp.name, "t.db"))
        self.catalog = server.Catalog(store)
        self.catalog._refresh()
        server.Handler.api = server.Api(store, self.catalog, {})
        server.Handler.api.updates.base = base + "/rien/"
        server.Handler.api.updates.direct = ""
        self.http = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.cookie = ""

    def tearDown(self):
        for s in (self.http, self.fake):
            s.shutdown()
            s.server_close()
        self.tmp.cleanup()

    def call(self, method, path, body=None, expect=200, headers=None):
        request = urllib.request.Request(
            "http://127.0.0.1:%d/%s" % (self.http.server_port, path), method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"X-Requested-With": "inventaire", "Cookie": self.cookie} if headers is None else headers)
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            data = response.read()
            self.assertEqual(response.status, expect, data)
            if response.headers.get("Set-Cookie"):
                self.cookie = response.headers["Set-Cookie"].split(";")[0]
            return json.loads(data) if "json" in response.headers["Content-Type"] else data.decode("utf-8-sig")

    def profile(self, name):
        return self.call("POST", "api/profiles", {"name": name, "color": "#D7263D"})["id"]

    def test_profiles(self):
        lea = self.profile("Léa")
        self.call("POST", "api/profiles", {"name": "LEA", "color": "#D7263D"}, 409)
        self.call("POST", "api/profiles", {"name": " ", "color": "#D7263D"}, 400)
        self.call("PUT", "api/profiles/%d" % lea, {"name": "Léa B", "color": "#1D5FBF"})
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "delta": 1})
        self.call("DELETE", "api/profiles/%d" % lea)
        self.assertEqual(self.call("GET", "api/inventory")["sets"], [])

    def test_inventory_per_profile(self):
        lea, tom = self.profile("Léa"), self.profile("Tom")
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "delta": 1})
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "delta": 1})
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "state": "monte", "note": "salon"})
        self.call("PUT", "api/items", {"profile_id": tom, "set_num": "42083-1", "delta": 1})
        mine = self.call("GET", "api/inventory?profile=%d" % lea)["sets"]
        self.assertEqual([s["set_num"] for s in mine], ["75192-1"])
        self.assertEqual({k: mine[0]["owners"][0][k] for k in ("quantity", "state", "note")},
                         {"quantity": 2, "state": "monte", "note": "salon"})
        state = self.call("GET", "api/state")
        self.assertEqual(state["total"], {"sets": 2, "boxes": 3, "parts": 2 * 7541 + 3599})
        self.call("PUT", "api/items", {"profile_id": tom, "set_num": "42083-1", "delta": -1})
        self.assertEqual(len(self.call("GET", "api/inventory")["sets"]), 1)
        self.call("PUT", "api/items", {"profile_id": 99, "set_num": "42083-1", "delta": 1}, 404)
        self.call("PUT", "api/items", {"profile_id": tom, "set_num": "0-1", "delta": 1}, 404)

    def test_catalog(self):
        lea = self.profile("Léa")
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "delta": 1})
        found = self.call("GET", "api/catalog?theme=158")
        self.assertEqual((found["total"], found["owned"]), (2, 1))
        missing = self.call("GET", "api/catalog?theme=158&owned=no&profile=%d" % lea)["sets"]
        self.assertEqual([s["set_num"] for s in missing], ["75185-1"])
        self.assertEqual(self.call("GET", "api/catalog?q=falcon+mill&owned=yes&profile=%d" % lea)["sets"][0]["set_num"], "75192-1")
        self.assertEqual(self.call("GET", "api/catalog?q=%25")["total"], 0)
        self.assertEqual([s["set_num"] for s in self.call("GET", "api/catalog?year=2018&sort=parts")["sets"]], ["71043-1", "42083-1"])
        self.assertEqual(self.call("GET", "api/catalog?sort=oldest")["sets"][0]["set_num"], "2017-1")
        themes = {t["id"]: t for t in self.call("GET", "api/themes")["themes"]}
        self.assertEqual({k: themes[158][k] for k in ("total", "owned", "first", "last", "set_num")},
                         {"total": 2, "owned": 1, "first": 2017, "last": 2017, "set_num": "75192-1"})
        self.assertEqual(themes[1]["owned"], 0)
        self.assertEqual(self.call("GET", "api/catalog?q=2017")["sets"][0]["set_num"], "2017-1")

    def test_parts(self):
        pieces = server.Handler.api.pieces
        waiting = self.call("GET", "api/parts?num=75192-1")
        self.assertEqual((waiting["ready"], waiting["parts"]), (False, []))
        pieces.refresh()
        self.assertEqual(pieces.error, "")
        found = self.call("GET", "api/parts?num=75192-1")       # la dernière version de l'inventaire
        self.assertEqual([(p["num"], p["name"], p["color"], p["quantity"], p["spare"], p["img"]) for p in found["parts"]], [
            ("3001", "Brick 2 x 4", "Noir", 7, False, "parts/elements/300126.jpg"), ("3001", "Brick 2 x 4", "Rouge", 3, False, ""),
            ("3001", "Brick 2 x 4", "Rouge", 1, True, ""), ("9999", "9999", "Very Rare", 1, False, "")])
        # BrickLink : l'élément de la photo, sinon le plus récent de la couleur, sinon le numéro de pièce.
        self.assertEqual([p["shop"] for p in found["parts"]], ["300126", "4100000", "4100000", "9999"])
        self.assertEqual(server.pieces.shop_code("10115312", "Sticker Sheet for Set 77246-1", 6581079, ""), "77246stk01")
        self.assertFalse(pieces.outdated())
        with sqlite3.connect(pieces.path) as db:        # base copiée par la version 1.3
            db.execute("DROP TABLE elements")
            db.execute("PRAGMA user_version=0")
        db.close()
        self.assertTrue(pieces.outdated())
        self.assertEqual([p["shop"] for p in self.call("GET", "api/parts?num=75192-1")["parts"]], ["300126", "3001", "3001", "9999"])
        pieces.refresh()
        self.assertEqual([(f["num"], f["name"], f["quantity"], f["parts"]) for f in found["figs"]], [("fig-000001", "Han Solo", 1, 4)])
        fig = self.call("GET", "api/parts?num=fig-000001")
        self.assertEqual((fig["name"], fig["parts"][0]["name"]), ("Han Solo", "Head"))
        self.assertEqual(self.call("GET", "api/parts?num=42083-1")["subsets"], [{"num": "75185-1", "quantity": 2, "name": "Tracker I"}])
        empty = self.call("GET", "api/parts?num=2017-1")
        self.assertEqual((empty["ready"], empty["parts"]), (True, []))
        self.call("GET", "api/parts?num=fig-9", expect=404)
        self.call("GET", "api/parts?num=0-1", expect=404)
        self.assertEqual(self.call("GET", "api/sources")["pieces"]["count"], 1)
        fakes.Fake.down = True          # une copie ratée laisse la précédente en place
        pieces.refresh()
        self.assertIn("impossible", pieces.error)
        self.assertEqual(len(self.call("GET", "api/parts?num=75192-1")["parts"]), 4)
        self.assertEqual([n for n in os.listdir(self.tmp.name) if n.startswith("pieces")], ["pieces.db"])

    def moc(self, **fields):
        return self.call("POST", "api/mocs", dict({"name": "Essai"}, **fields))["id"]

    def test_moc_parts(self):
        self.assertFalse(self.call("GET", "api/stock")["ready"])
        server.Handler.api.pieces.refresh()
        self.assertEqual(server.Handler.api.pieces.error, "")
        lea, tom = self.profile("Léa"), self.profile("Tom")
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "quantity": 2})
        moc = self.moc(name="", url="https://rebrickable.com/mocs/MOC-42/Ada%20L/petit-chateau/#details", profile_id=tom)
        lines = [("3001old", 0, 10), ("3001", 4, 8), ("3626", 9999, 5), ("3001pr1", 0, 2), ("zz", 1147, 1)]
        self.call("PUT", "api/mocs/%d/parts" % moc, {"text": "Part,Color,Quantity\n" + "\n".join("%s,%d,%d" % l for l in lines)})
        seen = self.call("GET", "api/mocs/%d" % moc)
        self.assertEqual((seen["num"], seen["designer"], seen["name"], seen["wanted"]), ("MOC-42", "Ada L", "Petit chateau", 26))
        # Deux sets : 14 noires, 6 rouges, 8 têtes. Une variante du moule compte, une pièce imprimée non.
        self.assertEqual({p["num"]: p["found"] for p in seen["parts"]}, {"3001old": 10, "3001": 6, "3626": 5, "3001pr1": 0, "zz": 0})
        self.assertEqual(self.call("GET", "api/mocs/%d?profile=%d" % (moc, tom))["found"], 0)
        card = self.call("GET", "api/mocs?profile=%d" % lea)["mocs"][0]
        self.assertEqual((card["wanted"], card["found"], card["profile_id"]), (26, 21, tom))
        self.call("POST", "api/mocs", {"url": "https://rebrickable.com/mocs/MOC-42/x/y/"}, 400)
        # Sans clé, une pièce imprimée n'est pas devinée.
        buy = self.call("GET", "api/moc-shopping?id=%d" % moc)
        self.assertEqual(buy["xml"].count("<ITEM>"), 1)
        self.assertIn("<ITEMID>3001</ITEMID><COLOR>5</COLOR><MINQTY>2</MINQTY>", buy["xml"])
        self.assertEqual([(p["num"], p["quantity"]) for p in buy["manual"]], [("3001pr1", 2), ("zz", 1)])
        self.call("PUT", "api/sources/rebrickable-key", {"key": "fausse"}, 400)
        self.call("PUT", "api/sources/rebrickable-key", {"key": "bonne-cle"})
        buy = self.call("GET", "api/moc-shopping?id=%d" % moc)
        self.assertIn("<ITEMID>3001pb01</ITEMID><COLOR>11</COLOR><MINQTY>2</MINQTY>", buy["xml"])
        asked = len(fakes.Fake.asked)
        self.call("GET", "api/moc-shopping?id=%d" % moc)
        self.assertEqual(len(fakes.Fake.asked), asked)      # numéros gardés sur le NAS
        self.call("DELETE", "api/profiles/%d" % tom)
        self.assertIsNone(self.call("GET", "api/mocs/%d" % moc)["profile_id"])

    def test_stock(self):
        server.Handler.api.pieces.refresh()
        lea = self.profile("Léa")
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "quantity": 2})
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "42049-1", "quantity": 1})
        stock = self.call("GET", "api/stock")
        self.assertEqual((stock["total"], stock["lots"], stock["sets"], stock["unknown"]), (2 * (7 + 3 + 1 + 4), 4, 1, 1))
        self.assertEqual([(p["num"], p["color"], p["quantity"], p["sets"]) for p in stock["parts"]][:2],
                         [("3001", "Noir", 14, ["75192-1"]), ("3626", "Rouge", 8, ["75192-1"])])
        self.assertEqual(stock["colors"][0], ["Noir", 14])
        first = stock["parts"][0]
        self.assertEqual([(s["set_num"], s["inside"]) for s in self.call("GET", "api/stock/sets?part=3001&color=%d" % first["color_id"])["sets"]], [("75192-1", 7)])
        self.assertEqual(self.call("GET", "api/stock/sets?part=3001&color=%d&profile=999" % first["color_id"])["sets"], [])
        self.assertEqual([p["num"] for p in self.call("GET", "api/stock?color=Rouge&q=brick")["parts"]], ["3001"])
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "state": "incomplet"})
        stock = self.call("GET", "api/stock?profile=%d" % lea)
        self.assertEqual((stock["total"], stock["incomplete"]), (0, 1))

    def test_loose_parts(self):
        self.call("GET", "api/part-search?q=brick", expect=400)
        server.Handler.api.pieces.refresh()
        lea, tom = self.profile("Léa"), self.profile("Tom")
        self.assertEqual(self.call("GET", "api/part-search?q=brique%202x4")["parts"][0]["num"], "3001")
        exact = self.call("GET", "api/part-search?q=300126")["parts"][0]
        self.assertEqual((exact["num"], exact["color_id"]), ("3001", 0))
        self.assertEqual(self.call("GET", "api/part-search?q=%25%25%25")["parts"], [])
        self.assertEqual([c["name"] for c in self.call("GET", "api/part-colors?part=3001")["colors"]], ["Noir", "Rouge"])
        self.call("GET", "api/part-colors?part=inconnue", expect=400)
        add = lambda who, color, delta, expect=200: self.call("PUT", "api/loose", {   # noqa: E731
            "profile_id": who, "part": "3001", "color": color, "delta": delta}, expect)
        add(lea, 0, 5)
        self.assertEqual(add(tom, 0, 2)["owners"], [{"profile_id": lea, "quantity": 5}, {"profile_id": tom, "quantity": 2}])
        add(lea, 77, 1, 400)
        add(99, 0, 1, 400)
        loose = self.call("GET", "api/stock?source=vrac")
        self.assertEqual((loose["total"], loose["parts"][0]["quantity"], len(loose["parts"][0]["owners"])), (7, 7, 2))
        self.assertEqual(self.call("GET", "api/stock")["total"], 0)
        moc = self.moc()
        self.call("PUT", "api/mocs/%d/parts" % moc, {"text": "Part,Color,Quantity\n3001old,0,10"})
        self.assertEqual(self.call("GET", "api/mocs/%d" % moc)["found"], 7)
        self.assertEqual(self.call("GET", "api/mocs/%d?profile=%d" % (moc, tom))["found"], 2)
        listed = self.call("GET", "api/loose.csv?profile=%d" % lea)
        self.assertEqual(listed.split(), ["Part,Color,Quantity", "3001,0,5"])
        self.assertEqual(self.call("POST", "api/loose/import", {"profile_id": tom, "text": listed})["parts"], 5)
        self.assertEqual(add(tom, 0, -100)["owners"], [{"profile_id": lea, "quantity": 5}])
        self.call("DELETE", "api/profiles/%d" % lea)
        self.assertEqual(self.call("GET", "api/stock?source=vrac")["total"], 0)

    def test_moc_lists(self):
        read = server.mocs.read_list
        self.assertEqual(read("\ufeffpart_num;color_id;Quantity;Is Spare\n3001;4;2;False\n3001;4;1;True\n3001;4;3;False"), {("3001", 4): 5})
        self.assertEqual(read("<INVENTORY><ITEM><ITEMTYPE>P</ITEMTYPE><ITEMID>3001</ITEMID><COLOR>5</COLOR><MINQTY>2</MINQTY></ITEM></INVENTORY>"), {("3001", 4): 2})
        for bad in ("", "a,b\n1,2", "Part,Color,Quantity\n3001,rouge,2", "Part,Color,Quantity\n3001,4,0", "<INVENTORY>", "<!DOCTYPE x><INVENTORY/>",
                    "<INVENTORY><ITEM><ITEMTYPE>M</ITEMTYPE><ITEMID>x</ITEMID></ITEM></INVENTORY>"):
            with self.assertRaises(server.mocs.MocError):
                read(bad)

    def test_moc_files(self):
        moc = self.moc()
        data = b"%PDF-" + bytes(range(256)) * 40
        half = len(data) // 2

        def send(offset, chunk, expect=200, kind="pdf", total=len(data)):
            self.call("PUT", "api/mocs/%d/file" % moc, {"kind": kind, "offset": offset, "total": total, "data": base64.b64encode(chunk).decode()}, expect)
        send(0, data[:half])
        self.call("GET", "api/moc-file?kind=pdf&id=%d" % moc, expect=404)
        send(half + 1, data[half:], 400)
        send(half, data[half:])
        self.assertTrue(self.call("GET", "api/mocs/%d" % moc)["pdf_at"])
        with urllib.request.urlopen("http://127.0.0.1:%d/api/moc-file?kind=pdf&id=%d" % (self.http.server_port, moc)) as answer:
            self.assertEqual((answer.read() == data, answer.headers["Content-Type"]), (True, "application/pdf"))
            self.assertIn("Notice%20Essai.pdf", answer.headers["Content-Disposition"])
        send(0, b"<html>", 400)
        send(0, b"<svg>", 400, "photo", 5)
        send(0, b"x", 400, "../../x", 1)
        self.call("DELETE", "api/mocs/%d" % moc)
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "mocs")), [])

    def test_moc_ideas(self):
        lea = self.profile("Léa")
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "quantity": 1})
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "42083-1", "quantity": 1})
        self.assertEqual(self.call("GET", "api/moc-ideas")["key"], False)
        self.call("PUT", "api/sources/rebrickable-key", {"key": "bonne-cle"})
        self.assertNotIn("bonne-cle", json.dumps([self.call("GET", "api/" + p) for p in ("sources", "state", "moc-ideas")]))
        for _ in range(100):
            seen = self.call("GET", "api/moc-ideas")
            if not seen["running"] and seen["ideas"]:
                break
            time.sleep(0.05)
        self.assertEqual([(m["num"], m["sets"][0]["set_num"]) for m in seen["ideas"]], [("MOC-1", "75192-1"), ("MOC-2", "75192-1")])
        self.assertEqual(seen["error"], "")
        server.Handler.api.pieces.refresh()
        idea = seen["ideas"][0]
        moc = self.moc(name=idea["name"], url=idea["url"], img_url=idea["img_url"], base_set="75192-1")
        self.assertEqual(self.call("GET", "api/moc-ideas")["ideas"][0]["moc_id"], moc)
        made = self.call("GET", "api/mocs/%d" % moc)
        self.assertEqual((made["whole_set"], made["wanted"], made["found"], made["base_name"]), (True, 15, 15, "Millennium Falcon"))

    def test_part_image(self):
        asked = []
        real, server.http_get = server.http_get, lambda url, *_: asked.append(url) or b"GIF89a"
        try:
            for _ in range(2):
                self.call("GET", "api/part-image?path=parts/elements/300126.jpg")
            for bad in ("../x.jpg", "parts/../../x.jpg", "parts//x.jpg", "https://ailleurs.example/x.jpg", "parts/x.svg", "parts/x.jpg?a", ""):
                self.call("GET", "api/part-image?path=" + urllib.parse.quote(bad), expect=404)
        finally:
            server.http_get = real
        self.assertEqual(asked, ["https://cdn.rebrickable.com/media/parts/elements/300126.jpg"])

    def test_scan(self):
        lea = self.profile("Léa")
        r = self.call("POST", "api/scan", {"code": "5702015868563"})
        self.assertEqual(([s["set_num"] for s in r["sets"]], r["sure"]), (["75185-1"], True))
        # « 2017 » est aussi un numéro de set : le nom départage.
        r = self.call("POST", "api/scan", {"code": "5702015591973"})
        self.assertEqual(([s["set_num"] for s in r["sets"]], r["sure"]), (["42049-1"], True))
        r = self.call("POST", "api/scan", {"code": "5702010000000"})
        self.assertEqual((len(r["sets"]), r["sure"]), (2, False))
        self.assertTrue(self.call("POST", "api/scan", {"code": "4290000000000"})["limited"])
        # Code inconnu : associé une fois, reconnu ensuite, même lu en UPC-A.
        r = self.call("POST", "api/scan", {"code": "0673419280000"})
        self.assertEqual(r["sets"], [])
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "10294-1", "delta": 1, "code": r["code"]})
        fakes.Fake.down = True
        r = self.call("POST", "api/scan", {"code": "673419280000"})
        self.assertEqual((r["sets"][0]["set_num"], r["sure"]), ("10294-1", True))
        r = self.call("POST", "api/scan", {"code": "https://www.lego.com/service/buildinginstructions/71043?x=1"})
        self.assertEqual(r["sets"][0]["set_num"], "71043-1")
        self.assertTrue(self.call("POST", "api/scan", {"code": "42083"})["sure"])

    def test_refresh_failure_keeps_catalog(self):
        fakes.Fake.down = True
        self.catalog._refresh()
        state = self.call("GET", "api/state")["catalog"]
        self.assertEqual(state["count"], 7)
        self.assertIn("impossible", state["error"])

    def test_csv_round_trip(self):
        lea = self.profile("Léa")
        self.call("POST", "api/sets", {"set_num": "99999", "name": "=Rare; \"set\"", "num_parts": 12})
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "99999-1", "quantity": 3, "note": "-a\nb"})
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "75192-1", "quantity": 1, "state": "neuf"})
        text = self.call("GET", "api/export.csv")
        before = self.call("GET", "api/inventory?sort=number")["sets"]
        self.call("DELETE", "api/profiles/%d" % lea)
        self.assertEqual(self.call("POST", "api/import", {"csv": text})["imported"], 2)
        after = self.call("GET", "api/inventory?sort=number")["sets"]
        for sets in (before, after):
            for s in sets:
                for o in s["owners"]:
                    o.pop("profile_id"), o.pop("added_at")
        self.assertEqual(before, after)
        r = self.call("POST", "api/import", {"csv": "profil,numero\nTom,42083\nTom,55555\n"})
        self.assertEqual((r["imported"], r["skipped"]), (1, ["55555-1"]))
        self.call("POST", "api/import", {"csv": "a,b\n1,2"}, 400)

    def test_access_code(self):
        self.call("PUT", "api/access-code", {"code": "123"}, 400)
        self.call("PUT", "api/access-code", {"code": "briques"})
        self.call("GET", "api/state")
        self.cookie = ""
        self.call("GET", "api/state", expect=401)
        self.call("GET", "api/export.csv", expect=401)
        self.call("PUT", "api/access-code", {"code": ""}, 401)
        self.call("POST", "api/login", {"code": "faux"}, 403)
        self.call("POST", "api/login", {"code": "briques"})
        self.call("GET", "api/state")
        self.cookie = ""
        for _ in range(5):
            self.call("POST", "api/login", {"code": "faux"}, 403)
        self.call("POST", "api/login", {"code": "briques"}, 429)

    def scan_of(self, name):
        self.call("POST", "api/sources/scan", {"source": name})
        for _ in range(200):
            state = self.call("GET", "api/sources")
            if not state["running"] and not state["catalog"]["running"]:
                return state
            time.sleep(.02)
        self.fail("scan trop long")

    def known(self, code):
        fakes.Fake.down = True
        sets = self.call("POST", "api/scan", {"code": code})["sets"]
        fakes.Fake.down = False
        return [s["set_num"] for s in sets]

    def test_sources(self):
        lea = self.profile("Léa")
        self.call("PUT", "api/items", {"profile_id": lea, "set_num": "10294-1", "delta": 1, "code": "0673419280000"})
        state = self.scan_of("opf")
        self.assertEqual((state["sources"]["opf"]["count"], state["mine"]), (1, 1))
        self.assertEqual((self.known("5702014800001"), self.known("5702014800002")), (["42083-1"], []))
        self.assertEqual(self.known("0673419280000"), ["10294-1"])      # la main l'emporte
        self.assertIn("clé", self.scan_of("brickset")["sources"]["brickset"]["error"])
        self.call("PUT", "api/sources/brickset-key", {"key": "fausse"}, 400)
        self.assertFalse(self.call("GET", "api/sources")["brickset_key"])

        # Limite atteinte au premier essai, puis reprise.
        fakes.Fake.limit = True
        self.call("PUT", "api/sources/brickset-key", {"key": "bonne-cle"})
        time.sleep(.3)
        self.assertIn("Limite", self.call("GET", "api/sources")["sources"]["brickset"]["error"])
        fakes.Fake.limit = False
        state = self.scan_of("brickset")
        self.assertEqual((state["sources"]["brickset"]["count"], state["sources"]["brickset"]["error"]), (4, ""))
        self.assertNotIn("bonne-cle", json.dumps(state))
        self.assertEqual((self.known("673419267496"), self.known("5702016110388")), (["75192-1"], ["71043-1"]))
        years = ",".join(a["year"] for a in fakes.Fake.asked[1:]).split(",")
        self.assertEqual({int(y) for y in years}, set(range(1985, 2022)))
        fakes.Fake.asked = []
        self.scan_of("brickset")
        self.assertEqual(["updatedSince" in a for a in fakes.Fake.asked], [True] * len(fakes.Fake.asked))

    def test_scan_by_name(self):
        rows, sure = self.names("LEGO Hogwarts Castle")
        self.assertEqual((rows, sure), (["71043-1"], False))

    def names(self, title):
        with server.Handler.api.store.connect() as db:
            rows, sure = server.rank_sets(db, [title])
            return [r["set_num"] for r in rows], sure

    def test_manuals(self):
        two = self.call("GET", "api/manuals?num=75192-1")["booklets"]
        self.assertEqual([b["title"] for b in two], ["Notice & livret (1/2)", "Notice & livret (2/2)"])
        self.assertEqual(self.call("GET", "api/manuals?num=10294-1")["booklets"], [])
        self.call("GET", "api/manuals?num=1-1", expect=404)
        with urllib.request.urlopen("http://127.0.0.1:%d/api/manual?num=75192-1&i=1" % self.http.server_port) as answer:
            data = answer.read()
            self.assertEqual(len(data), two[1]["size"])
            self.assertTrue(data.startswith(b"%PDF-/pdf/75192/2.pdf"))
            self.assertIn("attachment", answer.headers["Content-Disposition"])
            self.assertIn("Notice%2075192%20-%20Millennium%20Falcon%20%282-2%29.pdf", answer.headers["Content-Disposition"])
        self.call("GET", "api/manual?num=75192-1&i=2", expect=502)
        self.assertEqual(server.manuals.booklets_in('<h3>x</h3><a href="https://pirate.example/a.pdf" data-test="bi-card-link">'), [])

    def test_updates(self):
        updates = server.Handler.api.updates
        updates.base = self.base + "/maj/"
        view = self.call("GET", "api/update?force=1")
        self.assertEqual((view["available"], view["latest"]), (True, "9.0.0-0099"))
        self.assertEqual(self.call("GET", "api/state")["update"], "9.0.0-0099")
        for method, body in (("GET", None), ("POST", {"x": 1})):
            package = self.call(method, "paquets", body, headers={})["packages"][0]
            self.assertEqual((package["package"], package["version"]), ("inventaire-lego", "9.0.0-0099"))
        # GitHub garde l'ancienne fiche quelques minutes : seule la vérification directe voit la nouvelle, et elle reste acquise.
        entry = lambda version: {"version": version, "link": "", "md5": "0" * 32, "size": 5, "changelog": ""}   # noqa: E731
        updates.direct, updates.read = "direct", lambda url: entry("9.1.0-0100" if url == "direct" else "9.0.0-0099")
        self.assertEqual(self.call("GET", "api/update?force=1")["latest"], "9.1.0-0100")
        updates.checked = 0
        self.assertEqual(self.call("GET", "paquets", headers={})["packages"][0]["version"], "9.1.0-0100")
        updates.installed = "9.1.0-0100"
        self.assertFalse(self.call("GET", "api/update")["available"])

    def test_upgrade_from_1_0(self):
        path = os.path.join(self.tmp.name, "old.db")
        db = sqlite3.connect(path)
        db.executescript("CREATE TABLE barcodes(code TEXT PRIMARY KEY, set_num TEXT NOT NULL, created_at INTEGER NOT NULL);"
                         "INSERT INTO barcodes VALUES('1','75192-1',0);")
        db.close()
        with server.Store(path).connect() as db:
            self.assertEqual(db.execute("SELECT source FROM barcodes").fetchone()[0], "moi")

    def test_dsm_session(self):
        fake = fake_dsm.ThreadingHTTPServer(("127.0.0.1", 0), fake_dsm.Dsm)
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        server.Handler.api.dsm_sessions = server.dsm.Sessions(["http://127.0.0.1:%d" % fake.server_port])
        good = {"cookie": "id=bonne", "token": "jeton", "ip": "", "port": ""}
        self.assertEqual(self.call("POST", "dsm-check", good)["user"], "hillman")
        for change in ({"cookie": ""}, {"cookie": "id=autre"}, {"token": ""}):
            self.assertEqual(self.call("POST", "dsm-check", dict(good, **change))["user"], "")
        self.call("POST", "dsm-check", good, 404, {"X-Requested-With": "inventaire", "X-Forwarded-For": "1.2.3.4"})
        fake.shutdown()
        fake.server_close()

    def test_http_guards(self):
        self.call("POST", "api/profiles", {"name": "X", "color": "#000000"}, 403, headers={})
        self.call("GET", "../server.py", expect=404)
        self.call("GET", "%2e%2e/server.py", expect=404)
        self.call("GET", "api/inventory?profile=x", expect=400)
        self.assertIn("<title>", self.call("GET", ""))


if __name__ == "__main__":
    unittest.main()
