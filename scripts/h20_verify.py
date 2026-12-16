"""Cross-check H20 primary signal on raw candles with scalar operations."""
from pathlib import Path
import math
import json
import h12_data as h
from h20_data import ROOT


def check(sym,months):
    h.ROOT=ROOT
    bars={}
    for m in months:
        for x in h.rows(sym,"spot",m):
            i=(h.stamp(x[0])-h.START)//h.HOUR
            o,high,low,c,v,num,buy=[float(x[j]) for j in (1,2,3,4,7,8,10)]
            if min(o,high,low,c,v,num)>0 and high>=max(o,c) and low<=min(o,c) and buy>=0:
                bars[i]=(o,high,c,v)
    results=[]
    for start,end in ((0,8784),(8784,17544)):
        total=hits=orders=resolved=0
        nxt=start
        net=0
        for i in range(start,end-25):
            if i not in bars:
                continue
            try:
                avg=math.fsum(bars[j][3] for j in range(i-168,i))/168
            except KeyError:
                continue
            if bars[i][3]<3*avg or math.fsum(bars[j][3] for j in range(i-23,i+1))<1e6:
                continue
            total+=1
            enter=i>=nxt
            if enter:
                orders+=1
                nxt=i+24
            if not all(j in bars for j in range(i+2,i+26)):
                continue
            op=bars[i+2][0]
            hits+=int(max(bars[j][1] for j in range(i+2,i+26))>=1.2*op)
            if enter:
                resolved+=1
                net+=100*(bars[i+25][2]*.996/(op*1.004)-1)
        results.append((total,hits,orders,resolved,net))
    return results


def run():
    data=json.loads(Path("docs/research/h20-results.json").read_bytes())
    catalog=json.loads((ROOT/"catalog.json").read_bytes())
    keys=sorted(data["years"]["2024"]["24"]["bySymbol"])[::17]
    for sym in keys:
        for year,row in zip(("2024","2025"),check(sym,catalog[sym])):
            x=data["years"][year]["24"]["bySymbol"][sym]
            assert row[:4]==(x["signals"],x["hits"],x["orders"],x["complete"]), (sym,year,row,x)
            assert abs(row[-1]-x["netSumPct"])<1e-6
    for year in data["years"].values():
        primary=year["24"]
        trade=primary["features"]["volume"]["trade"]
        parts=list(primary["bySymbol"].values())
        assert sum(x["orders"] for x in parts)==trade["orders"]
        assert sum(x["complete"] for x in parts)==trade["complete"]
        assert abs(sum(x["netSumPct"] for x in parts)/trade["complete"]-trade["stressPct"])<1e-9
    print(len(keys),"symbols independently checked in both years")


if __name__=="__main__":
    run()
