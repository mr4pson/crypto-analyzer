"""H10 pre-expiry cash and carry screen. P&L in USDC under USD parity."""
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from statistics import mean
import sys

from h10_catalog import ASSETS, BEGIN, END, DAY, EXPIRIES, instrument, ms, symbol
from h10_data import STEP, archive_name


def execute(book, side, size):
    if not book["asks"] or not book["bids"] or float(book["bids"][0][0]) >= float(book["asks"][0][0]):
        raise ValueError("empty or crossed book")
    remaining, amount, last = size, 0., None
    for count, level in enumerate(book[side], 1):
        price, available = map(float, level[:2])
        if not (0 < price < float("inf") and 0 < available < float("inf")):
            raise ValueError("invalid price or quantity")
        if last is not None and (price-last)*(1 if side == "asks" else -1) <= 0:
            raise ValueError("incorrect level ordering")
        fill = min(available, remaining)
        remaining -= fill
        amount += fill*price
        if remaining < 1e-12:
            return amount/size, count
        last = price
    raise ValueError("insufficient depth")


def pnl(prices, quantity, high, scale):
    s0, f0, s1, f1 = prices
    spot, future, slip = .001*scale, .0005*scale, .0002*scale
    entry_cost = s0*(spot+slip)+f0*(future+slip)
    exit_cost = s1*(spot+slip)+f1*(future+slip)
    capital = s0+2*f0+entry_cost
    price_gain = (f0-s0)-(f1-s1)
    net = (price_gain-entry_cost-exit_cost)/capital
    buffer = min(2*f0+f0-high*1.01-f0*(future+slip),
                 2*f0+f0-f1-(f0+f1)*(future+slip))
    return dict(capital=capital*quantity, costs=(entry_cost+exit_cost)*quantity,
                pnlBeforeCapital=net, net=net-.03*20/365, minBufferFraction=buffer/(2*f0),
                zeroExitBasisGross=(f0-s0)/capital)


def assess(root, files, spec, asset, expiry):
    inst = instrument(asset, expiry)
    meta = spec["example"]
    contracts, face = (1, .01) if asset == "BTC" else (300, .001)
    if (spec["deliveries"][inst] != ms(expiry)+8*3600000 or meta["ctType"] != "linear"
            or meta["settleCcy"] != "USD" or meta["ctValCcy"] != asset
            or float(meta["ctVal"])*float(meta["ctMult"]) != face
            or contracts < float(meta["minSz"]) or not (contracts/float(meta["lotSz"])).is_integer()):
        raise ValueError(f"unexpected specification {inst}")
    quantity = contracts*face
    prices, levels, offsets, sources = [], [], [], {}
    for kind, days in [("open", 21), ("close", 1)]:
        day = expiry-days*DAY
        for future in (False, True):
            name = kind+("Future" if future else "Spot")
            item = json.loads((root/f"{inst}-{name}.json").read_bytes())
            book = item["book"]
            if (item["url"] != files[archive_name(asset, day, future)] or
                    book["instId"] != (inst if future else symbol(asset, False)) or
                    book["action"] != "snapshot" or not 0 <= int(book["ts"])-ms(day) < 1000):
                raise ValueError(f"unexpected {name} snapshot")
            sources[name] = dict(url=item["url"], sha256=item["sha256"])
            side = "asks" if (kind == "open") != future else "bids"
            price, n = execute(book, side, contracts if future else quantity)
            prices.append(price)
            levels.append(n)
            offsets.append(int(book["ts"])-ms(day))
    raw = (root/f"{inst}-marks.json").read_bytes()
    highs = {int(t): v for t, v in json.loads(raw).items()}
    if (sorted(highs) != list(range(ms(expiry-21*DAY), ms(expiry-DAY), STEP))
            or not all(isfinite(v) and v > 0 for v in highs.values())):
        raise ValueError("invalid mark history")
    return dict(instrument=inst, quantity=quantity, contracts=contracts, entry=str(expiry-21*DAY),
                exit=str(expiry-DAY), prices=prices, levels=levels, offsetsMs=offsets,
                entryPremium=prices[1]/prices[0]-1, exitBasis=prices[3]/prices[2]-1,
                normal=pnl(prices, quantity, max(highs.values()), 1),
                stress=pnl(prices, quantity, max(highs.values()), 2),
                sources=sources, markHigh=max(highs.values()), markSha256=sha256(raw).hexdigest())


def decision(rows):
    if len(rows) != 3:
        raise ValueError("incomplete sample")
    avg = mean(r["stress"]["net"] for r in rows)
    wins = sum(r["stress"]["net"] > 0 for r in rows)
    buffer = min(r["stress"]["minBufferFraction"] for r in rows)
    return dict(meanEntry=mean(r["entryPremium"] for r in rows),
                zeroExitBasisGross=mean(r["stress"]["zeroExitBasisGross"] for r in rows),
                normal=mean(r["normal"]["net"] for r in rows), stress=avg, wins=wins,
                minBuffer=buffer, simulate=avg > 0 and wins >= 2 and buffer > 0)


def run(root):
    specs = json.loads((root/"spec.json").read_bytes())
    files = json.loads((root/"catalog.json").read_bytes())
    result = {}
    for asset in ASSETS:
        days = [BEGIN+i*DAY for i in range((END-BEGIN).days+1)]
        common = [d for d in days if all(archive_name(asset, d, f) in files for f in (True, False))]
        rows = [assess(root, files, specs[asset], asset, d) for d in EXPIRIES]
        result[asset] = dict(spec=specs[asset], commonDays=len(common), rows=rows, **decision(rows))
    return result


if __name__ == "__main__":
    output = run(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(output, indent=2, allow_nan=False)+"\n", encoding="utf8")
    for name, values in output.items():
        print(name, values["normal"], values["stress"], values["simulate"])
