import unittest, sys, os, itertools
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import banti_catalog as bc, provider_router as r

DATA = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app/data/banti_catalog.txt"), encoding="utf-8").read()
_ids = itertools.count(1)

class Col:
    def __init__(s): s.docs = []
    def _m(s, d, q):
        for k, v in q.items():
            if isinstance(v, dict):
                if "$exists" in v:
                    if (k in d) != v["$exists"]: return False
                elif "$ne" in v:
                    if d.get(k) == v["$ne"]: return False
                else: return False
            elif d.get(k) != v: return False
        return True
    def find(s, q=None): return [d for d in s.docs if s._m(d, q or {})]
    def find_one(s, q): 
        f = s.find(q); return f[0] if f else None
    def insert_one(s, d):
        d = dict(d); d["_id"] = next(_ids); s.docs.append(d)
        return type("R", (), {"inserted_id": d["_id"]})
    def update_one(s, q, u, upsert=False):
        d = s.find_one(q)
        if not d and upsert:
            d = {"_id": next(_ids), **{k: v for k, v in q.items() if not isinstance(v, dict)}}; s.docs.append(d)
        if not d: return
        d.update(u.get("$set", {}))
        for k, v in u.get("$addToSet", {}).items(): d.setdefault(k, []); d[k] += [v] if v not in d[k] else []
    def distinct(s, f): return list({d.get(f) for d in s.docs})

class Parse(unittest.TestCase):
    def test_real_catalog(self):
        prods, problems = bc.parse_catalog(DATA)
        self.assertEqual(len(prods), 51)
        by = {p["pid"]: p for p in prods}
        self.assertEqual(len(by["166"]["plans"]), 8)
        self.assertEqual(len(by["65"]["plans"]), 11)
        self.assertEqual(len(by["69"]["plans"]), 12)
        self.assertEqual(by["66"]["name"], "XYZ CHEATS FF ROOT")
        self.assertTrue(all(p["maintenance"] for p in by["66"]["plans"]))
        self.assertTrue(by["175"]["plans"][0]["auto"])
        self.assertEqual(by["166"]["plans"][0]["stock_snapshot"], 153)
        self.assertEqual(by["166"]["plans"][0]["usd"], 0.23)
        self.assertEqual(by["165"]["plans"][2]["label"], "3 TOKEN ~ 12 BOT")
        self.assertEqual(by["138"]["plans"][3]["u_inr"], 1500.0)
        # truncated last price is reported, never guessed
        self.assertEqual(len(by["54"]["plans"]), 3)
        self.assertTrue(any("PID 54" in x and "truncated" in x for x in problems))
    def test_tab_format(self):
        p, _ = bc.parse_catalog("ABC FF\t12\t1 DaYs [Stock: 5] | U: ₹10 | R: ₹5 | Pro: $0.50")
        self.assertEqual((p[0]["pid"], p[0]["plans"][0]["usd"]), ("12", 0.5))

class Import(unittest.TestCase):
    def setUp(self):
        self.P, self.L, self.S = Col(), Col(), Col()
        self.parsed, _ = bc.parse_catalog(DATA)
    def test_import_hidden_and_idempotent(self):
        rep = bc.import_catalog(self.parsed, 28, self.P, self.L)
        self.assertEqual(rep["products_new"], 51)
        n_plans = len(self.L.docs)
        self.assertTrue(all(p["active"] is False and p["category"] == "" for p in self.P.docs))
        bc.import_catalog(self.parsed, 28, self.P, self.L)
        self.assertEqual((len(self.P.docs), len(self.L.docs)), (51, n_plans))
    def test_category_permanent_across_reimport(self):
        bc.import_catalog(self.parsed, 28, self.P, self.L)
        cat, done, missing = bc.set_category(["166", "142", "999"], "free fire", self.P, self.S)
        self.assertEqual((done, missing), (["166", "142"], ["999"]))
        pl = self.L.find_one({"banti_product_id": "166", "banti_duration": "1 DaYs"})
        pl["normal_price"] = 777  # admin edit
        bc.import_catalog(self.parsed, 28, self.P, self.L)
        prod = self.P.find_one({"banti_catalog_pid": "166"})
        self.assertEqual((prod["category"], prod["category_locked"], prod["active"]), ("free fire", True, True))
        self.assertEqual(self.L.find_one({"banti_product_id": "166", "banti_duration": "1 DaYs"})["normal_price"], 777)
    def test_category_reuses_existing_spelling(self):
        bc.import_catalog(self.parsed, 28, self.P, self.L)
        self.P.insert_one({"name": "x", "category": "FREE FIRE", "active": True})
        cat, _, _ = bc.set_category(["166"], "free fire", self.P, self.S)
        self.assertEqual(cat, "FREE FIRE")
    def test_markup_like_panelstore_and_manual_price_safe(self):
        bc.import_catalog(self.parsed, 28, self.P, self.L, 250, 75)
        pl = self.L.find_one({"banti_product_id": "166", "banti_duration": "1 Hours"})
        self.assertEqual(pl["normal_price"], round(6.44 * 3.5, 2))      # cost x (1+250%)
        self.assertEqual(pl["reseller_price"], round(6.44 * 1.75, 2))   # cost x (1+75%)
        other = self.L.find_one({"banti_product_id": "166", "banti_duration": "3 Hours"})
        other["normal_price"] = 999  # admin edited by hand
        bc.reprice_plans(self.L, 30, 300, 100)                          # rate + markup change
        self.assertEqual(self.L.find_one({"banti_product_id": "166", "banti_duration": "1 Hours"})["normal_price"], round(0.23 * 30 * 4, 2))
        self.assertEqual(other["normal_price"], 999)                    # untouched
        self.assertEqual(other["original_normal_price"], round(0.75 * 30 * 4, 2))

    def test_price_export(self):
        from app import price_export as px
        bc.import_catalog(self.parsed, 28, self.P, self.L)
        bc.set_category(["166", "66"], "FREE FIRE", self.P, self.S)
        rows = px.build_rows(self.P.find(), self.L.find(), {"banti": True, "panelstore": True}, 28)
        self.assertEqual(len(rows), len(self.L.docs))
        live = [r for r in rows if r[11] == "166" and r[2] == "1 Hours"][0]
        self.assertEqual((live[0], live[5], live[6], live[10]), ("FREE FIRE", "banti", 6.44, "Live"))
        self.assertTrue(any(r[10] == "Maintenance" for r in rows))
        self.assertTrue(any(r[10] == "Hidden (no category)" for r in rows))
        self.assertTrue(px.to_csv_bytes(rows).startswith(b"\xef\xbb\xbf"))

    def test_cost_uses_admin_rate(self):
        bc.import_catalog(self.parsed, 28, self.P, self.L)
        pl = self.L.find_one({"banti_product_id": "166", "banti_duration": "1 Hours"})
        self.assertEqual(pl["api_cost"], round(0.23 * 28, 2))
        self.assertEqual(r.select_provider(pl, {"banti": True, "panelstore": True}, 30)["cost_inr"], round(0.23 * 30, 2))
        m = self.L.find_one({"banti_product_id": "66"})
        self.assertIsNone(r.select_provider(m, {"banti": True, "panelstore": True}, 28))  # maintenance
    def test_link_picks_cheapest_across_providers(self):
        bc.import_catalog(self.parsed, 28, self.P, self.L)
        tgt = self.P.insert_one({"name": "XYZ Cheats FF", "category": "FREE FIRE", "active": True}).inserted_id
        ps = self.L.insert_one({"product_id": tgt, "name": "1 Day", "duration": "1 Day", "api_provider": "panelstore",
                                "panelstore_pid": 5, "api_cost": 100.0, "normal_price": 150, "active": True}).inserted_id
        self.L.insert_one({"product_id": tgt, "name": "7 Days", "duration": "7 Days", "api_provider": "panelstore",
                           "panelstore_pid": 6, "api_cost": 10.0, "normal_price": 150, "active": True})
        rep = bc.link_product("166", tgt, self.P, self.L)
        self.assertEqual(sorted(rep["linked"]), ["1 Days", "7 Days"])
        plan = self.L.find_one({"_id": ps})
        en = {"banti": True, "panelstore": True}
        # Banti 1 Day = 2.40*28 = 67.2 < 100 -> banti
        self.assertEqual(r.select_provider(plan, en, 28)["provider"], "banti")
        # rate raised to 50 -> 120 > 100 -> panelstore
        self.assertEqual(r.select_provider(plan, en, 50)["provider"], "panelstore")
        # 7 days: panelstore 10 vs banti 6.30*28=176.4 -> panelstore
        p7 = self.L.find_one({"duration": "7 Days", "panelstore_pid": 6})
        self.assertEqual(r.select_provider(p7, en, 28)["provider"], "panelstore")
        # linked Banti plan hidden as standalone; relink is safe
        self.assertFalse(self.L.find_one({"banti_product_id": "166", "banti_duration": "1 DaYs"})["active"])
        self.assertEqual(bc.link_product("166", tgt, self.P, self.L)["linked"], [])
        # Panelstore sync refreshes legacy cost -> router uses fresh cost, not stale copy
        plan["api_cost"] = 10.0
        self.assertEqual(r.select_provider(plan, en, 28)["provider"], "panelstore")
        # Banti off -> panelstore remains
        self.assertEqual(r.select_provider(plan, {"banti": False, "panelstore": True}, 28)["provider"], "panelstore")

if __name__ == "__main__":
    unittest.main()
