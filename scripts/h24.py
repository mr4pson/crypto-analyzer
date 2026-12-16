"""H24 retrospective portfolio diagnostic. Run from repository root."""
from h22_h23 import (np, ROOT, REPORT, BOUNDS, context, events, design, expit, json, csv)
from datetime import date, timedelta
from collections import deque

START, END = BOUNDS[1], BOUNDS[-1]
N = END - START
D = date(2025, 1, 1)
FEES = (.002, .004)


def select(t, coin, k):
    queue, held, trades = deque(), set(), []
    free = list(range(k))
    for hour, a in zip(t, coin):
        while queue and queue[0][0]+24 <= hour:
            _, old, slot = queue.popleft()
            held.remove(old)
            free.append(slot)
        if free and a not in held:
            item = (hour, a, free.pop())
            held.add(a)
            queue.append(item)
            trades.append(item)
    return np.array(trades).T


def shuffled(t, slots, rng):
    hours = []
    for s in np.unique(slots):
        u = t[slots == s]
        gaps = np.diff(np.r_[2, u, N+24]) - 24
        gaps[0] += 24
        gaps[-1] -= 24
        assert min(gaps) >= 0
        hours.extend(2 + 24*np.arange(len(u)) + np.cumsum(rng.permutation(gaps))[:-1])
    return np.sort(hours)


def draw(t, pool, rng):
    out = np.empty(len(t), int)
    until = {}
    for i, hour in enumerate(t):
        choices = pool[hour-2]
        assert len(choices) >= 10
        while True:
            a = choices[rng.integers(len(choices))]
            if until.get(a, 0) <= hour:
                out[i] = a
                until[a] = hour+24
                break
    return out


def portfolio(p, t, a, k, fee, capital=10000):
    op = p[t, a, 0]
    idx = t[:, None]+np.arange(24)
    rel = p[idx, a[:, None], 3]/op[:, None]
    valid = np.isfinite(op)
    rel[~np.logical_and.accumulate(np.isfinite(rel), axis=1)] = 0
    rel /= 1+fee
    rel[:, -1] *= 1-fee
    # Release proceeds before the next open. An unfilled order reserves its cash.
    rel[~valid] = 1
    cash, head = float(capital), 0
    size = np.empty(len(t))
    for i, hour in enumerate(t):
        while head < i and t[head]+24 <= hour:
            cash += size[head]*rel[head, -1]
            head += 1
        assert i-head < k and cash >= -1e-7
        size[i] = cash/(k-i+head)
        cash -= size[i]
    change = np.diff(rel, axis=1, prepend=1)*size[:, None]
    nav = 10000+np.cumsum(np.bincount(idx.ravel(), change.ravel(), minlength=len(p)))
    gains = (rel[:, -1]-1)*size
    assert np.isclose(nav[-1], 10000+gains.sum()) and nav.min() > 0
    return nav, gains, size, int((~valid).sum()), int((valid & (rel[:, -1] == 0)).sum())


def daily(nav):
    x = np.r_[10000, nav[23::24]]
    return x[1:]/x[:-1]-1


def stats(nav):
    r = daily(nav)
    x = np.r_[10000, nav]
    cut = 365*24-1
    return dict(total=nav[-1]/100-100, y25=nav[cut]/100-100,
                y26=100*(nav[-1]/nav[cut]-1), dd=100*(x/np.maximum.accumulate(x)-1).min(),
                sharpe=float(r.mean()/r.std(ddof=1)*np.sqrt(365)) if r.std() else 0.)


def intervals(series):
    weeks = (np.arange(N//24)+D.weekday())//7
    counts = np.bincount(weeks)
    w = np.random.default_rng(24).multinomial(len(counts), np.ones(len(counts))/len(counts), 10000)
    denom = w@counts
    result = {}
    for label, r in series.items():
        b = w@np.bincount(weeks, weights=r)/denom
        result[label] = [100*r.mean(), *np.percentile(100*b, [5, 95])]
    return result


def run():
    model = json.loads((REPORT/'h23-results.json').read_bytes())['model']
    symbols = json.loads((ROOT/'panel.json').read_bytes())['symbols']
    panel = np.load(ROOT/'panel.npy', mmap_mode='r')
    ok, ret, m = context(panel)
    _, i, j, x = events(panel, np.load(ROOT/'oi.npy'), ok, ret, m)
    score = expit(design(x, np.array(model['mean']), np.array(model['scale']))@model['coefficients'])
    keep = (i >= START) & (i < END-25) & (score >= model['threshold'])
    order = np.lexsort((j[keep], -score[keep], i[keep]))
    times, coins = i[keep][order]-START+2, j[keep][order]
    p = panel[START:END]
    pool = [np.flatnonzero(row) for row in ok[START:END]]
    t, a, slots = select(times, coins, 10)
    dates = [D+timedelta(days=int(u//24)) for u in t]
    btc_up = panel[START+t-2, -2, 3] > panel[START+t-26, -2, 3]
    from scipy.optimize import brentq
    def balance(cost):
        return portfolio(p,t,a,10,cost)[0][-1]-10000
    extra = dict(gross=stats(portfolio(p,t,a,10,0)[0]),
                 breakEvenSidePct=100*brentq(balance,0,.004))
    results = {}
    curves = {}
    for fee in FEES:
        nav, gains, sizes, cancelled, lost = portfolio(p, t, a, 10, fee)
        curves[fee] = nav
        top = np.sort(gains)[-int(np.ceil(len(t)*.05)):].sum()
        nofeb = np.array([d.strftime('%Y-%m') != '2025-02' for d in dates])
        row = dict(main=stats(nav), trades=len(t)-cancelled, cancelled=cancelled, lost=lost,
                   slotUtilization=100*len(t)*24/(10*N), signals=len(times),
                   topUSD=top, topSharePct=100*top/gains.sum(), withoutTopPct=(gains.sum()-top)/100,
                   withoutFebPct=stats(portfolio(p,t[nofeb],a[nofeb],10,fee)[0])['total'],
                   regimes=[dict(btcUp=b, count=int(mask.sum()), gain=gains[mask].sum(),
                                 tradePct=100*np.mean(gains[mask]/sizes[mask]))
                            for b, mask in [(True, btc_up), (False, ~btc_up)]])
        for k in (5, 15):
            u, c, _ = select(times, coins, k)
            row[str(k)] = dict(stats(portfolio(p,u,c,k,fee)[0]), trades=len(u))
        row['half'] = stats(portfolio(p,t,a,10,fee,5000)[0])
        basket = np.flatnonzero(ok[START-1])
        rel = p[:, basket, 3]/p[0, basket, 0]
        rel[~np.logical_and.accumulate(np.isfinite(rel), axis=0)] = 0
        hold = rel.mean(1)*10000/(1+fee)
        hold[-1] *= 1-fee
        row['hold'] = dict(stats(hold), count=len(basket), gaps=int((rel[-1]==0).sum()))
        r = daily(nav)
        series = dict(main=r, minusCash=r, hold=daily(hold), minusHold=r-daily(hold))
        for mode in ('same', 'random'):
            runs, metrics, misses, losses = [], [], [], []
            complete, full_totals = [], []
            for seed in range(2400,3400):
                rng = np.random.default_rng(seed)
                u = t if mode == 'same' else shuffled(t, slots, rng)
                c = draw(u, pool, rng)
                path, _, _, miss, loss = portfolio(p,u,c,10,fee)
                if miss == loss == 0:
                    complete.append(daily(path))
                    full_totals.append(path[-1]/100-100)
                if seed >= 2600:
                    if len(complete) == 200:
                        break
                    continue
                metrics.append(stats(path))
                runs.append(daily(path))
                misses.append(miss)
                losses.append(loss)
            assert len(complete) == 200
            series[mode+'Full'] = np.mean(complete,axis=0)
            row[mode+'Full'] = dict(lastSeed=seed, median=np.median(full_totals), p95=np.percentile(full_totals,95))
            totals = [s['total'] for s in metrics]
            row[mode] = {key:np.median([s[key] for s in metrics]) for key in metrics[0]}
            row[mode].update(p95=np.percentile(totals,95), cancelled=sum(misses), losses=sum(losses))
            series[mode] = np.mean(runs,axis=0)
            series['minus'+mode] = r-series[mode]
        series['timing'] = series['same']-series['random']
        series['timingFull'] = series['sameFull']-series['randomFull']
        series['selectionFull'] = r-series['sameFull']
        row['dailyPct'] = intervals(series)
        results[str(fee)] = row
        print(fee, row['main'], row['dailyPct']['timing'], row['dailyPct']['minussame'])
    with (REPORT/'h24-daily.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['dateUTC','baseUSDT','stressUSDT'])
        for n in range(N//24):
            writer.writerow([D+timedelta(days=n), *[round(v[n*24+23], 6) for v in curves.values()]])
    with (REPORT/'h24-trades.csv').open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['dateUTC','hourUTC','symbol','stressSize','stressPnL'])
        writer.writerows(zip(dates,t%24,np.array(symbols)[a],sizes,gains))
    (REPORT/'h24-results.json').write_text(json.dumps(dict(results,posthoc=extra),indent=2,allow_nan=False,default=int)+'\n')


if __name__ == '__main__':
    run()

