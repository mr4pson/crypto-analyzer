"""Build shared hourly panel, retaining gaps. All dates in UTC."""
from pathlib import Path
from datetime import datetime,timezone
from hashlib import sha256
from io import BytesIO,TextIOWrapper
from zipfile import ZipFile
import csv
import json

from h20 import np,h,OFFSET
from h22_data import ROOT,BENCH
from h11_data import slots,DAYS

FIRST=h.START-OFFSET*h.HOUR
END=int(datetime(2026,12,1,tzinfo=timezone.utc).timestamp()*1000)
T=(END-FIRST)//h.HOUR
BOUNDS=[OFFSET,OFFSET+8784,OFFSET+17544,T]


def oi(sym,digest):
    raw=np.full(T*12,np.nan)
    for d in DAYS:
        if str(d)<"2023-12-01":
            continue
        name=f"{sym}-metrics-{d}.zip"
        file=Path("tmp/h11")/name
        archive=file.read_bytes()
        check=sha256(archive).hexdigest()
        if check!=file.with_name(name+".CHECKSUM").read_text().split()[0]:
            raise ValueError(name)
        digest.update((name+check).encode())
        with ZipFile(BytesIO(archive)) as z:
            with z.open(z.namelist()[0]) as stream:
                unique,_=slots(csv.reader(TextIOWrapper(stream,encoding="utf-8-sig")),sym,
                               "metrics",d,include_rows=True)
        for t,row in unique.items():
            start=(d-datetime(2023,12,1).date()).days*288
            assert 0<=t<288 and row[0][:10]==str(d)
            raw[start+t]=float(row[2])
    return delayed(raw)


def delayed(raw):
    # At close of bar i use the observation at its OPEN or up to 60m earlier.
    idx=np.maximum.accumulate(np.where(np.isfinite(raw),np.arange(len(raw)),-1))[::12]
    age=np.arange(len(idx))*12-idx
    levels=np.where((idx>=0)&(age<=12),raw[idx],np.nan)
    change=np.full(len(idx),np.nan)
    change[24:]=np.log(levels[24:]/levels[:-24])
    return change


def run():
    cat=json.loads((ROOT/"catalog.json").read_bytes())
    syms=list(cat)
    assert syms[-2:]==BENCH and len(syms)==219
    panel=np.full((T,len(syms),7),np.nan)
    digest=sha256()
    for j,(s,ms) in enumerate(cat.items()):
        for month in ms:
            h.ROOT=ROOT if s in BENCH or month.startswith("2026") else Path("tmp/h20")
            name=Path(h.key(s,"spot",month)).name
            check=(h.ROOT/"spot"/(name+".CHECKSUM")).read_text().split()[0]
            digest.update((name+check).encode())
            seen=set()
            for row in h.rows(s,"spot",month):
                if tuple(row) in seen:
                    continue
                seen.add(tuple(row))
                i,rem=divmod(h.stamp(row[0])-FIRST,h.HOUR)
                if rem or not 0<=i<T or not np.isnan(panel[i,j,0]):
                    raise ValueError((s,month,i))
                panel[i,j]=[float(row[k]) for k in (1,2,3,4,7,8,10)]
    for j in range(len(syms)):
        a=panel[:,j]
        valid=np.isfinite(a).all(1)&(a[:,:6]>0).all(1)&(a[:,6]>=0)
        valid&=(a[:,1]>=np.maximum(a[:,0],a[:,3]))&(a[:,2]<=np.minimum(a[:,0],a[:,3]))
        a[~valid]=np.nan
    ois=np.column_stack([oi(s,digest) for s in BENCH])
    np.save(ROOT/"panel.npy",panel)
    np.save(ROOT/"oi.npy",ois)
    meta=dict(symbols=syms,digest=digest.hexdigest(),hours=T,
              files=sum(map(len,cat.values())),oiFiles=2*sum(str(d)>="2023-12-01" for d in DAYS))
    (ROOT/"panel.json").write_text(json.dumps(meta))
    print(meta["digest"],meta["files"])


if __name__=="__main__":
    run()
