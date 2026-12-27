import numpy as np
import pandas as pd
from rangeScalpResearch import load,assets
from marketDataLoader import loadMarketData

def frames(directory):
    data={}
    for asset in sorted(assets):
        try:
            frame=loadMarketData(directory,asset,15,start='2024-12-01',end='2026-12-01') if directory else load(asset)
        except ValueError as error:
            if asset!='TON': raise
            print('Excluded',asset,str(error),flush=True)
            continue
        if not (frame.time.diff().dropna()==900).all() or len(frame)!=730*96: raise ValueError(asset)
        data[asset]=frame
    return data

def events(data):
    counts=[]
    for asset,frame in data.items():
        close=frame.close
        drop=1-close/close.rolling(16).max().shift()
        liquid=frame.volume.rolling(96).sum()>=2000000
        prices=frame.open.to_numpy()
        for level in (.03,.05,.08,.12):
            lastExit=-1
            for index in np.flatnonzero(((drop>=level)&(drop.shift()<level)&liquid).to_numpy()):
                entry=index+1
                if entry<lastExit or entry+24>=len(prices) or frame.time.iloc[entry]<1767225600: continue
                lastExit=entry+24
                returns=prices[entry+1:lastExit+1]/prices[entry]-1
                hits=np.flatnonzero(returns>=.02)
                counts.append(dict(asset=asset,drop=level,hit=bool(len(hits)),minutes=int((hits[0]+1)*15) if len(hits) else None,net=(1+returns[-1])*(.9995*.998)/(1.0005*1.002)-1,worst=returns.min()))
    raw=pd.DataFrame(counts)
    return {str(round(level*100)):dict(count=len(group),hits=int(group.hit.sum()),medianHitMinutes=float(group.minutes.median()),meanNetAt6hPct=round(float(group.net.mean()*100),3),winAt6hPct=round(float((group.net>0).mean()*100),2)) for level,group in raw.groupby('drop')}

if __name__=='__main__': print(events(frames(None)))
