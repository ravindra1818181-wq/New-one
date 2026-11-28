import unittest, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import provider_router as r

ON = {"panelstore": True, "banti": True}

def plan(*opts, **kw):
    return {"provider_options": list(opts), "duration": "30 Days", **kw}

PS = lambda cost, pid=7, **k: {"provider": "panelstore", "pid": pid, "cost_inr": cost, **k}
BT = lambda usd, pid="109", dur="30 Days", **k: {"provider": "banti", "pid": pid, "duration": dur, "cost_usd": usd, **k}

class Router(unittest.TestCase):
    def test_currency_default_and_custom(self):
        self.assertEqual(r.banti_inr_cost(0.5, 28), 14.0)
        self.assertEqual(r.banti_inr_cost(0.5, 30), 15.0)
        self.assertIsNone(r.banti_inr_cost(0, 28)); self.assertIsNone(r.banti_inr_cost("x", 28))
    def test_cheapest_banti(self):
        c = r.select_provider(plan(PS(20), BT(0.5)), ON, 28)
        self.assertEqual(c["provider"], "banti")
    def test_rate_change_flips_choice(self):
        p = plan(PS(20), BT(0.5))
        self.assertEqual(r.select_provider(p, ON, 50)["provider"], "panelstore")
    def test_provider_off(self):
        p = plan(PS(20), BT(0.5))
        self.assertEqual(r.select_provider(p, {"panelstore": True, "banti": False}, 28)["provider"], "panelstore")
        self.assertIsNone(r.select_provider(plan(BT(0.5)), {"panelstore": True, "banti": False}, 28))
        self.assertTrue(r.plan_is_orderable(plan(PS(20), BT(0.5)), {"panelstore": False, "banti": True}, 28))
    def test_maintenance_and_stock(self):
        self.assertEqual(r.select_provider(plan(BT(0.5, maintenance=True), PS(20)), ON, 28)["provider"], "panelstore")
        self.assertEqual(r.select_provider(plan(PS(5, stock=0), BT(0.5)), ON, 28)["provider"], "banti")
        self.assertIsNone(r.select_provider(plan(PS(5, stock=0)), ON, 28))
    def test_missing_cost_pid_duration(self):
        self.assertIsNone(r.select_provider(plan(PS(None)), ON, 28))
        self.assertIsNone(r.select_provider(plan(PS(0)), ON, 28))
        self.assertIsNone(r.select_provider(plan(PS(5, pid=None)), ON, 28))
        self.assertIsNone(r.select_provider(plan(BT(0.5, dur="")), ON, 28))
        self.assertIsNone(r.select_provider(plan(BT(None)), ON, 28))
    def test_tie_deterministic(self):
        self.assertEqual(r.select_provider(plan(BT(0.5), PS(14)), ON, 28)["provider"], "panelstore")
        self.assertEqual(r.select_provider(plan(PS(14, pid=9), PS(14, pid=3)), ON, 28)["pid"], 3)
    def test_aditya_never_selected(self):
        p = plan({"provider": "aditya", "pid": 1, "cost_inr": 1})
        self.assertIsNone(r.select_provider(p, {**ON, "aditya": True}, 28))
    def test_legacy_plans(self):
        banti = {"api_provider": "banti", "banti_product_id": "5", "banti_duration": "7 Days", "api_cost_usd": 1, "duration": "7 Days"}
        self.assertEqual(r.select_provider(banti, ON, 28)["cost_inr"], 28.0)
        ps = {"api_provider": "panelstore", "panelstore_pid": 11, "api_cost": 99.0, "duration": "1 Day", "api_stock": 3}
        self.assertEqual(r.select_provider(ps, ON, 28)["pid"], 11)
        self.assertTrue(r.plan_is_orderable({"duration": "x"}, ON, 28))  # manual plan unaffected
    def test_no_eligible_not_orderable(self):
        self.assertFalse(r.plan_is_orderable(plan(BT(0.5)), {"panelstore": False, "banti": False}, 28))
    def test_order_fields(self):
        f = r.order_fields(r.select_provider(plan(BT(0.5, requires_android_id=True)), ON, 28))
        self.assertEqual((f["api_provider"], f["banti_product_id"], f["banti_duration"], f["api_cost"], f["api_requires_android_id"]), ("banti", "109", "30 Days", 14.0, True))
        f = r.order_fields(r.select_provider(plan(PS(20, pid="7")), ON, 28))
        self.assertEqual((f["api_provider"], f["panelstore_pid"], f["api_cost"]), ("panelstore", 7, 20.0))
    def test_idempotent_selection(self):
        p = plan(PS(20), BT(0.5)); self.assertEqual(r.select_provider(p, ON, 28), r.select_provider(p, ON, 28))

if __name__ == "__main__":
    unittest.main()
