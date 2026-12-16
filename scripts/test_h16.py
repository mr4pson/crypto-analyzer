import json
import unittest
from pathlib import Path
from h16 import merge, summarize, OUT


def sample(dt,expiry):
    return dict(secid="SiH0",description={"LSTTRADE":expiry},columns=["TRADEDATE"],data=[[dt]])


class ArchiveTests(unittest.TestCase):
    def test_merge_and_decade(self):
        a,b = sample("2019-12-30","2020-03-19"),sample("2020-01-03","2020-03-19")
        cs,joined = merge([b,a,sample("2030-01-08","2030-03-21")])
        self.assertEqual(len(cs),2)
        self.assertEqual(joined,["SiH0"])
        self.assertEqual(cs[0]["data"],a["data"]+b["data"])

    def test_duplicate_and_conflict(self):
        a = sample("2020-01-03","2020-03-19")
        for b in (a,sample("2020-01-06","2020-03-20"),sample("2010-01-05","2020-03-19")):
            with self.assertRaises(ValueError):
                merge([a,b])

    def test_gap_counts(self):
        r = summarize({"halt":None},[dict(outgoingValid=False,incomingValid=True)])
        self.assertIn("coverage",r["failed"])
        self.assertIn("rollPct",r["failed"])

    def test_candle_controls(self):
        evidence = json.loads(Path("docs/research/h16-candles.json").read_bytes())
        checks = 0
        for path in OUT.glob("series_*.json"):
            for c in json.loads(path.read_bytes()):
                code = c["secid"]
                if code not in evidence or code=="SVZ6":
                    continue
                bars = evidence[code]["ohlcv"]
                for row in c["data"]:
                    r = dict(zip(c["columns"],row))
                    d = r["TRADEDATE"]
                    if d in bars:
                        self.assertEqual([r[k] for k in ("OPEN","HIGH","LOW","CLOSE","VOLUME")],bars[d],(code,d))
                        checks += 1
        self.assertEqual(checks,34)

    def test_expanded_calendar(self):
        r = json.loads(Path("docs/research/h16-results.json").read_bytes())
        self.assertEqual(r["supplement"]["addedDates"],["2020-09-11","2020-09-14"])
        self.assertFalse(r["unconditionalReplay"])
        self.assertEqual(r["assets"]["MIX"]["marchRolls"][0]["date"],"2022-03-25")
