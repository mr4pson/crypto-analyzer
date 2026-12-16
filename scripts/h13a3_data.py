"""Fetch MOEX mini series and exact 10-minute execution bars, cache per requested key."""
from h13a_review import inputs, a, read, Path, json
from h13_data import fetch_paginated_history, fetch_json, BASE_URL
from concurrent.futures import ThreadPoolExecutor

CACHE = Path("tmp/h13a3")
MINI = dict(BR=("BM","BRM"),NG=("NR","NGM"),GOLD=("GN","GOLDM"),
            SILV=("S1","SILVM"),Si=("UM","USDM"),MIX=("MM","MXI"))


def small(s,code):
    return MINI[s][0]+code[2:] if s in MINI else None


def store(p,v):
    tmp = p.with_suffix('.partial')
    tmp.write_text(json.dumps(v,ensure_ascii=False),encoding='utf-8')
    tmp.replace(p)


def series(job):
    code,asset = job
    path = CACHE/f'{code}.json'
    if not path.exists():
        p = f'history/engines/futures/markets/forts/boards/rfud/securities/{code}.json'
        block = fetch_paginated_history(p,'2023-12-01','2026-11-30')
        rows = [dict(zip(block['columns'],r)) for r in block['data']]
        store(path,{r['TRADEDATE']:r for r in rows if r['ASSETCODE']==asset})
    return code,read(path)


def bars(pair):
    code,d = pair
    path = CACHE/f'{code}_{d}.json'
    if path.exists():
        return
    url = f'{BASE_URL}/engines/futures/markets/forts/boards/rfud/securities/{code}/candles.json'
    block = fetch_json(url+f'?from={d}&till={d}&interval=10&iss.meta=off')['candles']
    out = {}
    for raw in block['data']:
        r = dict(zip(block['columns'],raw))
        stamp = r['begin']
        if stamp[:10]==d and stamp[11:16] in ('10:10','10:20','10:30'):
            out[stamp[11:16]] = [r['open'],r['close'],r['volume']]
    store(path,out)


def schedule(data,mini):
    days,_,_,front,_,i = data
    daily = []
    chosen = {}
    for t in range(i,len(days)):
        for s,f in front.items():
            code = f[t]['secid']
            if t==i or code!=f[t-1]['secid']:
                alt = small(s,code)
                chosen[s] = [code]
                if alt and all(a.is_valid_bar(mini[alt].get(d)) for d in days[t-5:t]):
                    chosen[s].append(alt)
        daily.append(dict(chosen))
    return daily


def retry(what):
    from time import sleep
    from http.client import HTTPException
    def call(job):
        for attempt in range(6):
            try:
                return what(job)
            except (OSError,HTTPException,RuntimeError) as err:
                if attempt==5:
                    print(job,err,flush=True)
                    raise
                sleep(1+attempt)
    return call


def run():
    CACHE.mkdir(exist_ok=True,parents=True)
    data = inputs()
    days,_,_,front,_,i = data
    jobs = {(small(s,c['secid']),MINI[s][1]) for s,f in front.items() if s in MINI for c in f[i:]}
    with ThreadPoolExecutor(6) as pool:
        mini = dict(pool.map(retry(series),sorted(jobs)))
        daily = schedule(data,mini)
        pairs = set()
        for j,active in enumerate(daily):
            for s,codes in active.items():
                prev = daily[j-1][s] if j else []
                if a.is_new_week(days,j+i,i) or codes!=prev:
                    pairs.update((code,days[j+i]) for code in codes+prev)
        print(len(mini),len(pairs),flush=True)
        for k,_ in enumerate(pool.map(retry(bars),sorted(pairs))):
            if k%250==0:
                print(k,flush=True)
    store(CACHE/'schedule.json',daily)


if __name__=='__main__':
    run()
