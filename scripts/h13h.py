"""H13h, historical cash allocation scenarios. No broker interaction."""
from collections import deque
from math import floor
from statistics import mean
import h13d as h
from h13a2 import ROOT, FUND_FEE as F
from h13a3 import run_case

LEVELS = (20,30,35,40)


def openings():
    result = {}
    blocks = [h.read(ROOT/'benchmarks.json')['LQDT'],h.read(ROOT/'LQDT_tqbr_h13a2.json')]
    for block in blocks:
        for values in block['data']:
            row = dict(zip(block['columns'],values))
            result[row['TRADEDATE']] = row['OPEN']
    return result


class Reserve:
    def __init__(self, mode, tax, quotes):
        self.mode,self.tax,self.quotes = mode,tax,quotes
        self.lots = deque()
        self.qty = self.trades = 0
        self.pending = self.cost = self.levy = self.prev = 0.
        self.weights = []

    def sell(self,n,price):
        assert 0<n<=self.qty
        self.qty -= n
        self.cost += n*price*F
        self.trades += 1
        net = n*price*(1-F)
        basis = 0.
        while n:
            head = self.lots[0]
            take = min(head[0],n)
            basis += take*head[1]
            head[0] -= take
            n -= take
            if not head[0]:
                self.lots.popleft()
        due = max(0.,net-basis)*self.tax
        self.levy += due
        self.pending += net-due

    def begin(self,j,day,cash,nav,previous,targets):
        price = self.quotes.get(day)
        if not price:
            return cash
        cash += self.pending
        self.pending = 0.
        if self.mode=='dyn':
            if targets is None:
                return cash
            planned = nav*sum(abs(v) for v in targets.values())
            reserve = .15*nav+.30*max(previous,planned)
            target = min(.8*nav,max(0.,nav-reserve))
            if abs(target-self.qty*self.prev)<.05*nav and cash>=reserve:
                return cash
        elif j==0:
            target = nav*int(self.mode)/100
        else:
            return cash
        desired = floor(target/(price*(1+F)))
        if desired>self.qty:
            n = min(desired-self.qty,floor(max(0.,cash)/(price*(1+F))))
            if n:
                self.lots.append([n,price*(1+F)])
                self.trades += 1
                self.cost += n*price*F
                self.qty += n
                cash -= n*price*(1+F)
        elif desired<self.qty:
            self.sell(self.qty-desired,price)
        return cash

    def finish(self,cash,price,last):
        self.prev = price
        self.weights.append(self.qty*price/(cash+self.pending+self.qty*price))
        if last and self.qty:
            self.sell(self.qty,price)
        return self.pending+self.qty*price


def metrics(cap,years,values):
    path = h.np.array([cap]+values)
    return dict(end=values[-1],cagr=100*((values[-1]/cap)**(1/years)-1),
                dd=100*(1-min(path/h.np.maximum.accumulate(path))))


def run():
    data,_ = h.prepare()
    dates = data[0][1:]
    years = (h.date.fromisoformat(dates[-1])-h.date.fromisoformat(dates[0])).days/365
    ci = h.bootstrap(dates)
    wf = h.weekly_factory(h.inputs(),data)
    orig = h.read(h.OUT/'h13d-results.json')
    with (h.OUT/'h13efg.csv').open() as f:
        refs = {(r['model'],int(r['cap']),int(r['bps']),float(r['tax'])):float(r['end'])
                for r in h.csv.DictReader(f) if r['rule']=='base'}
    quotes = openings()
    assert quotes[dates[0]]==data[4] and dates[-1] in quotes
    rows,daily = [],[]
    for name,key in [('A','positive12'),('B','pnl12')]:
        w,_ = wf(orig['plans'][key],name=='A')
        bundle = (*data[:3],w,*data[4:])
        for cap in h.CAPS:
            for bps in (6,12):
                for tax in (0,.13):
                    for mode in ('50','0','60','70','80','dyn'):
                        fund = Reserve(mode,tax,quotes)
                        hist,cov,forced,missing,fees,levy,log = run_case(
                            bundle,cap,True,3,fee=bps/10000,tax=tax,quick=True,reserve=fund)
                        assert not missing
                        vals = [r[1] for r in hist]
                        m = metrics(cap,years,vals)
                        ret = h.np.array(h.changes(vals,cap))
                        if mode=='50':
                            assert abs(m['end']-refs[name,cap,bps,tax])<.01
                            ref,br = m.copy(),ret
                        avg,lo,hi = ci(ret-br)
                        for level in LEVELS:
                            gap = [c-level/100*g for _,v,c,g,_ in hist]
                            m[f'days{level}'] = sum(x<0 for x in gap)
                            m[f'gap{level}'] = max(0.,-min(gap))
                            m[f'first{level}'] = next((r[0] for x,r in zip(gap,hist) if x<0),'')
                        ok = (m['cagr']>ref['cagr'] and m['dd']<=ref['dd'] and lo>0
                              and m['days35']==0 and not forced)
                        info = dict(model=name,cap=cap,bps=bps,tax=tax,mode=mode)
                        rows.append(dict(**info,**m,delta=m['cagr']-ref['cagr'],avg=avg,lo=lo,hi=hi,
                                         fundOnly=metrics(cap,years,[r[-1] for r in hist])['cagr'],
                                         avgFund=100*mean(fund.weights),fundTrades=fund.trades,
                                         fundFees=fund.cost,fundTax=fund.levy,futuresFees=fees,
                                         futuresTax=levy,forced=len(forced),passed=bool(ok)))
                        for day,v,c,g,_ in hist:
                            daily.append([*info.values(),day,round(v,2),round(c,2),round(g,2),
                                          *(round(c-level/100*g,2) for level in LEVELS)])
    with (h.OUT/'h13h.csv').open('w',newline='') as f:
        writer = h.csv.DictWriter(f,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    with (h.OUT/'h13h-daily.csv').open('w',newline='') as f:
        writer = h.csv.writer(f)
        writer.writerow([*info,'day','value','cash','gross',*(f'buffer{x}' for x in LEVELS)])
        writer.writerows(daily)
    print(len(rows),len(daily),'passed',sum(r['passed'] for r in rows))


if __name__=='__main__':
    run()
