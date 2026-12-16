"""Audit only. No raw identifiers or wallet-level metrics in reports."""
import sys
import hashlib
import json
from time import sleep
from urllib.request import Request,urlopen
from h21_data import ROOT, DATES, REV

sys.path.insert(0,"tmp/h21-packages")
import duckdb

START,MID,END=1767225600000,1775001600000,1782864000000


def snapshots():
    con=duckdb.connect()
    hashes=json.loads((ROOT/"hashes.json").read_bytes())
    for name,digest in hashes.items():
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest
    for i,d in enumerate(DATES):
        con.execute(f"""CREATE VIEW p{i} AS SELECT DISTINCT "user" AS wallet
            FROM '{ROOT.as_posix()}/positions_{d}.parquet' WHERE size<>0""")
        con.execute(f"""CREATE VIEW v{i} AS SELECT DISTINCT "user" AS wallet
            FROM '{ROOT.as_posix()}/account_values_{d}.parquet' WHERE account_value IS NOT NULL""")
    q=con.execute("""SELECT count(*) cohort, count(v0.wallet) initial_balance,
        count(v1.wallet) april_balance, count(v2.wallet) july_balance,
        count(p1.wallet) april_positions, count(p2.wallet) july_positions,
        count(*) filter(where p1.wallet is not null and p2.wallet is not null) all_positions,
        count(*) filter(where v0.wallet is not null and v1.wallet is not null and v2.wallet is not null) all_balances
        FROM p0 LEFT JOIN v0 USING(wallet) LEFT JOIN v1 USING(wallet) LEFT JOIN v2 USING(wallet)
        LEFT JOIN p1 USING(wallet) LEFT JOIN p2 USING(wallet)""")
    counts=dict(zip([x[0] for x in q.description],q.fetchone()))
    sample=con.execute("""SELECT wallet FROM p0 ORDER BY sha256('H21/'||wallet) LIMIT 32""").fetchall()
    return counts,[s[0] for s in sample],hashes


def ask(user,kind,**kw):
    req=Request("https://api.hyperliquid.xyz/info",json.dumps(dict(type=kind,user=user,**kw)).encode(),
                {"Content-Type":"application/json"})
    sleep(1.15)
    with urlopen(req,timeout=18) as resp:
        return json.load(resp)


def probe(user):
    history=dict(ask(user,"portfolio"))["perpAllTime"]["pnlHistory"]
    times=[x[0] for x in history]
    flags={"pointsNearAllBoundaries":all(any(abs(t-d)<=86400000 for t in times) for d in (START,MID,END)),
           "dailyOrBetter":sum(START<=t<END for t in times)>=181}
    for kind in ("userNonFundingLedgerUpdates","userFillsByTime","userFunding"):
        block=ask(user,kind,startTime=START,endTime=END-1)
        flags[kind+"Nonempty"]=bool(block)
        flags[kind+"FirstPageSize"]=len(block)
        flags[kind+"AtLeast500"]=len(block)>=500
        if kind=="userFillsByTime":
            flags["fillsAt2000"]=len(block)>=2000
    return flags


def run(live):
    counts,sample,hashes=snapshots()
    cache=ROOT/"pilot.json"
    if live:
        pilot=json.loads(cache.read_bytes()) if cache.exists() else []
        for u in sample[len(pilot):]:
            pilot.append(probe(u))
            cache.write_text(json.dumps(pilot))
    if cache.exists():
        pilot=json.loads(cache.read_bytes())
        assert len(pilot)==32
        totals={k:sum(item[k] for item in pilot) for k in pilot[0]}
    else:
        saved=json.loads(open("docs/research/h21-results.json").read())
        assert saved["hashes"]==hashes
        totals=saved["totals"]
    assert counts["all_balances"]<=min(counts["april_balance"],counts["july_balance"])
    assert counts["all_positions"]<=min(counts["april_positions"],counts["july_positions"])
    out=dict(revision=REV,hashes=hashes,counts=counts,pilotSize=32,totals=totals)
    print(counts,out["totals"])
    with open("docs/research/h21-results.json","w") as stream:
        json.dump(out,stream,indent=2)


if __name__=="__main__":
    run("--live" in sys.argv)
