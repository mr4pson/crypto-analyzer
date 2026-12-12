import unittest
from research_audit import START, STEP, ledger, returns


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.trade = [START, START, START+2*STEP, "A", "B", 1., 1]
        self.data = {a: dict(perp={START: [100.], START+2*STEP: [100.]},
                             mark={START+STEP: [100., 100., 100., 100.]},
                             rates={START+2*STEP+15: .001}) for a in ("A", "B")}

    def test_same_price_and_funding(self):
        result = ledger(self.data, [self.trade], {}, 20)
        self.assertEqual(result["funding"], 0)
        self.assertAlmostEqual(result["turnover"], 1000)
        self.assertAlmostEqual(result["total"], -.002)

    def test_late_exit_funding(self):
        self.data["A"]["rates"] = {}
        self.assertAlmostEqual(ledger(self.data, [self.trade], {})["funding"], .25)
        self.assertEqual(ledger(self.data, [self.trade], {}, raw=True)["funding"], 0)

    def test_legs_repriced_on_delay(self):
        prices = {f"{a}/{t}": dict(opens=[100., 105. if a == "A" and t > START else 100.])
                  for a in self.data for t in self.trade[1:3]}
        self.assertAlmostEqual(ledger(self.data, [self.trade], prices, 0, delay=1)["total"], .0125)

    def test_drawdown_includes_initial_cash(self):
        result = returns([900, 950, 990])
        self.assertAlmostEqual(result["drawdown"], .1)
        self.assertAlmostEqual(result["total"], -.01)
