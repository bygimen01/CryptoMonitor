import argparse
import csv
import json
import sqlite3
import time
from decimal import Decimal
from urllib.request import Request, urlopen

apiUrls = ('https://api.cr.bot/v1/getMarketData', 'https://api.cr.bot/v1/exchange/getMarketData', 'https://api.cr.bot/v1/exchange/getMarkets', 'https://api.cr.bot/exchange/getMarketData', 'https://app.cr.bot/api/exchange/v1/getMarketData', 'https://app.cr.bot/api/exchange/getMarketData', 'https://api.cr.bot/exchange/v1/getMarketData', 'https://api.crypt.bot/exchange/v1/getMarketData', 'https://cr.bot/exchange/v1/getMarketData', 'https://app.cr.bot/exchange/v1/getMarketData')

def fetchMarkets():
    errors = []
    for apiUrl in apiUrls:
        try:
            with urlopen(Request(apiUrl,headers={'Accept':'application/json','User-Agent':'CryptoMonitor/1.0'}),timeout=15) as response:
                markets = parseMarkets(json.load(response))
            if markets:
                print(f'Working endpoint: {apiUrl}',flush=True)
                return markets
            raise ValueError('Empty market response')
        except (OSError,ValueError,KeyError,ArithmeticError) as error:
            errors.append(f'{apiUrl}: {error}')
    raise ValueError('; '.join(errors))

def parseMarkets(payload):
    if isinstance(payload, dict):
        payload = payload.get('result', payload.get('data', payload.get('markets')))
    if isinstance(payload, dict):
        payload = payload.get('items', payload.get('markets'))
    if not isinstance(payload, list):
        raise ValueError('Unexpected market response')
    return [(market['base'], market['quote'], str(market['last_trade_at']), str(Decimal(str(market['last_price'])))) for market in payload if market.get('last_trade_at') and market.get('last_price') and Decimal(str(market['last_price'])) > 0]

def simulate(prices, drop, target, fixed=False):
    capital, fee = Decimal('911.21'), Decimal('.005')
    peak = prices[0]
    entry = Decimal('.9935') if fixed else peak*(1-drop)
    quantity = profit = Decimal(0)
    cycles = 0
    for price in prices[1:]:
        if not quantity:
            if price < entry:
                quantity = capital/entry*(1-fee)
                exitPrice = Decimal('1.0046') if fixed else entry*(1+target)/(1-fee)**2
            else:
                peak = max(peak, price)
                entry = Decimal('.9935') if fixed else peak*(1-drop)
        elif price > exitPrice:
            profit += quantity*exitPrice*(1-fee)-capital
            cycles += 1
            quantity = Decimal(0)
            peak = price
            entry = Decimal('.9935') if fixed else peak*(1-drop)
    openPnl = quantity*prices[-1]*(1-fee)-capital if quantity else Decimal(0)
    return cycles, profit, openPnl

def report(database):
    rows = []
    for base, quote in database.execute('SELECT DISTINCT base,quote FROM trades').fetchall():
        prices = [Decimal(record[0]) for record in database.execute('SELECT price FROM trades WHERE base=? AND quote=? ORDER BY tradeTime',(base,quote))]
        if len(prices)<2:
            continue
        strategies = [(Decimal(drop)/100,Decimal(target)/100,False) for drop in ('0.25','0.5','1','2') for target in ('0.1','0.25','0.5','1')]
        if (base,quote)==('USDC','USDT'):
            strategies.append((Decimal(0),Decimal(0),True))
        for drop,target,fixed in strategies:
            cycles,profit,openPnl = simulate(prices,drop,target,fixed)
            rows.append([base+'/'+quote,quote,'fixed .9935' if fixed else str(drop*100),'fixed 1.0046' if fixed else str(target*100),len(prices),cycles,float(profit),float(openPnl),float((profit+openPnl)/Decimal('911.21')*100)])
    rows.sort(key=lambda row:row[-1],reverse=True)
    with open('cryptoReport.csv','w',newline='') as file:
        writer=csv.writer(file)
        writer.writerow(['pair','quote','entryDropPercent','targetPercent','observations','cycles','realizedProfitQuote','openPnlQuote','totalReturnPercent'])
        writer.writerows(rows)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--minutes',type=float,default=340)
    parser.add_argument('--once',action='store_true')
    parser.add_argument('--selfTest',action='store_true')
    args=parser.parse_args()
    if args.selfTest:
        prices=list(map(Decimal,['1','.9934','1.0047','.9934','1.0047']))
        cycles,profit,openPnl=simulate(prices,Decimal(0),Decimal(0),True)
        assert cycles==2 and Decimal('1.8')<profit<Decimal('2.2') and openPnl==0
        print('SELF TEST PASSED')
        return
    database=sqlite3.connect('cryptoMarkets.db')
    database.execute('CREATE TABLE IF NOT EXISTS trades (base TEXT,quote TEXT,tradeTime TEXT,price TEXT,PRIMARY KEY(base,quote,tradeTime))')
    deadline=time.monotonic()+args.minutes*60
    successes=0
    try:
        while True:
            try:
                markets=fetchMarkets()
                if not markets:
                    raise ValueError('No markets returned')
                with database:
                    database.executemany('INSERT OR IGNORE INTO trades VALUES (?,?,?,?)',markets)
                successes+=1
                print(f'Markets: {len(markets)}',flush=True)
            except (OSError,ValueError,KeyError,ArithmeticError) as error:
                print(f'API error: {error}',flush=True)
                if args.once:
                    raise
            if args.once or time.monotonic()>=deadline:
                break
            time.sleep(min(15,max(0,deadline-time.monotonic())))
    finally:
        report(database)
        database.close()
    if not successes:
        raise RuntimeError('No successful market requests')

if __name__=='__main__':
    main()
