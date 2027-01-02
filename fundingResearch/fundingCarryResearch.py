import argparse
import itertools
import json
import pathlib

import numpy as np
import pandas as pd

assets = ('BTC', 'ETH', 'SOL')
capital = 1000.
spotBudget = 250.
marginBudget = 500.
spotFee = .002
perpFee = .0005
maintenance = .01
periods = {'calibration': ('2025-01-15', '2025-07-01'), 'validation': ('2025-07-01', '2026-01-01'), 'retrospective': ('2026-01-01', '2026-12-01')}
scenarios = {'normal': .001, 'stress': .003}

def load(directory):
    index = pd.date_range('2025-01-01', '2026-12-01', freq='h', inclusive='left', tz='UTC')
    history = {}
    for asset in assets:
        data = {}
        for category in ('spot', 'perp', 'mark', 'funding'):
            files = sorted((directory / asset / category).glob('*.zip'))
            if len([file for file in files if len(file.stem) == 7]) != 23:
                raise ValueError(f'Incomplete monthly files: {asset} {category} {len(files)}')
            if category == 'funding':
                frame = pd.concat([pd.read_csv(file) for file in files], ignore_index=True)
                timestamps = pd.to_datetime(frame.calc_time, unit='ms', utc=True)
                if ((timestamps - timestamps.dt.floor('h')).dt.total_seconds() > 60).any():
                    raise ValueError(f'Unexpected funding timestamp {asset}')
                frame.index = timestamps.dt.floor('h')
                frame = frame.sort_index()
                if not frame.index.is_unique or not np.isfinite(frame.last_funding_rate).all() or not frame.funding_interval_hours.isin([1, 2, 4, 8]).all():
                    raise ValueError(f'Invalid funding events {asset}')
                gaps = frame.index.to_series().diff().dt.total_seconds().to_numpy()[1:] / 3600
                expected = frame.funding_interval_hours.to_numpy()[1:]
                alternate = frame.funding_interval_hours.to_numpy()[:-1]
                if not ((gaps == expected) | (gaps == alternate)).all() or frame.index[0] > index[8] or frame.index[-1] < index[-8]:
                    raise ValueError(f'Missing funding events {asset}')
                rate = frame.last_funding_rate.reindex(index)
                data['funding'] = rate.fillna(0.).to_numpy()
                data['rate'] = rate
            else:
                frames = []
                for file in files:
                    frame = pd.read_csv(file, header=None, usecols=[0, 1, 2, 3, 4])
                    frame = frame[pd.to_numeric(frame[0], errors='coerce').notna()].astype(float)
                    frames.append(frame)
                frame = pd.concat(frames, ignore_index=True)
                timestamp = frame[0].to_numpy()
                timestamp = np.where(timestamp > 1e14, timestamp / 1000, timestamp)
                frame.index = pd.to_datetime(timestamp, unit='ms', utc=True)
                frame = frame.sort_index()
                if not frame.index.equals(index):
                    raise ValueError(f'Incomplete hourly prices {asset} {category}')
                values = frame[[1, 2, 3, 4]].to_numpy()
                if not np.isfinite(values).all() or (values <= 0).any() or (values[:, 1] < values[:, [0, 2, 3]].max(axis=1)).any() or (values[:, 2] > values[:, [0, 1, 3]].min(axis=1)).any():
                    raise ValueError(f'Invalid prices {asset} {category}')
                data[category] = values
        data['annual'] = {days: data['rate'].fillna(0).rolling(days * 24, min_periods=days * 24).sum().shift(1).to_numpy() * (365 / days) for days in (1, 3, 7)}
        history[asset] = data
    return index, history

def replay(index, history, start, end, policy, friction):
    first, last = index.searchsorted(pd.Timestamp(start, tz='UTC')), index.searchsorted(pd.Timestamp(end, tz='UTC'))
    cash = peak = capital
    position = None
    fees = funding = basisPnl = 0.
    profits = []
    drawdown = 0.
    liquidations = 0
    heldHours = 0
    trades = []
    def exitPosition(hour, reason):
        nonlocal position, cash, fees, basisPnl
        asset, quantity, spotEntry, perpEntry, margin, entryHour, entryFees, received = position
        values = history[asset]
        spotExit = values['spot'][hour, 0] * (1 - friction)
        perpExit = values['perp'][hour, 0] * (1 + friction)
        exitFee = quantity * (spotExit * spotFee + perpExit * perpFee)
        pricePnl = quantity * (spotExit - spotEntry + perpEntry - perpExit)
        net = pricePnl + received - entryFees - exitFee
        cash += quantity * spotExit + margin + quantity * (perpEntry - perpExit) - exitFee
        fees += exitFee
        basisPnl += pricePnl
        profits.append(net)
        trades.append(dict(asset=asset, entry=str(index[entryHour]), exit=str(index[hour]), net=net, funding=received, reason=reason))
        position = None
    for hour in range(first, last):
        exited = False
        if position:
            asset, quantity, spotEntry, perpEntry, margin, entryHour, entryFees, received = position
            values = history[asset]
            payment = quantity * values['mark'][hour, 0] * values['funding'][hour]
            margin += payment
            received += payment
            funding += payment
            position = (asset, quantity, spotEntry, perpEntry, margin, entryHour, entryFees, received)
            heldHours += 1
            equityAtOpen = margin + quantity * (perpEntry - values['mark'][hour, 0])
            forceExit = equityAtOpen <= .40 * quantity * values['mark'][hour, 0]
            annual = values['annual'][policy['lookbackDays']][hour]
            basis = values['perp'][hour-1, 3] / values['spot'][hour-1, 3] - 1
            if hour == last - 1 or forceExit or (hour % 24 == 1 and hour - entryHour >= 24 and (annual < policy['exitAnnual'] or basis < -.005)):
                exitPosition(hour, 'end' if hour == last-1 else 'margin' if forceExit else 'signal')
                exited = True
        if not position and not exited and hour % 24 == 1 and hour < last - 1:
            candidates = []
            for asset, values in history.items():
                annual = values['annual'][policy['lookbackDays']][hour]
                basis = values['perp'][hour-1, 3] / values['spot'][hour-1, 3] - 1
                if annual >= policy['entryAnnual'] and basis >= policy['minimumBasis']:
                    candidates.append((annual, asset))
            if candidates and cash >= spotBudget + marginBudget + 2:
                _, asset = max(candidates)
                values = history[asset]
                spotEntry = values['spot'][hour, 0] * (1 + friction)
                perpEntry = values['perp'][hour, 0] * (1 - friction)
                quantity = spotBudget / spotEntry
                entryFee = quantity * (spotEntry * spotFee + perpEntry * perpFee)
                cash -= spotBudget + marginBudget + entryFee
                fees += entryFee
                position = (asset, quantity, spotEntry, perpEntry, marginBudget, hour, entryFee, 0.)
        equity = cash
        if position:
            asset, quantity, spotEntry, perpEntry, margin, entryHour, entryFees, received = position
            values = history[asset]
            high = values['mark'][hour, 1]
            marginAtHigh = margin + quantity * (perpEntry - high)
            if marginAtHigh <= maintenance * quantity * high:
                liquidations += 1
                return dict(qualified=False, liquidations=liquidations, reason='Potential liquidation: hourly mark high', trades=len(profits), netPnl=None, returnPct=None, maxDrawdownPct=None)
            spotClose = values['spot'][hour, 3] * (1 - friction)
            perpClose = values['perp'][hour, 3] * (1 + friction)
            equity += quantity * spotClose * (1 - spotFee) + margin + quantity * (perpEntry - perpClose) - quantity * perpClose * perpFee
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak * 100)
    return dict(netPnl=cash-capital, returnPct=(cash/capital-1)*100, maxDrawdownPct=drawdown, trades=len(profits), wins=int(sum(value>0 for value in profits)), fees=fees, funding=funding, basisPnl=basisPnl, heldHours=heldHours, liquidations=liquidations, tradeDetails=trades)

def run(directory):
    index, history = load(directory)
    policies = [dict(lookbackDays=days, entryAnnual=entry, exitAnnual=exit, minimumBasis=basis) for days,entry,exit,basis in itertools.product((1,3,7),(.06,.12,.24),(-.03,.0),(-.002,0.))]
    results = []
    for policy in policies:
        scores = {scenario: replay(index, history, *periods['calibration'], policy, friction) for scenario, friction in scenarios.items()}
        results.append(dict(policy=policy, calibration=scores))
    def passes(result, minimumReturn=.5):
        return result['returnPct'] is not None and result['returnPct']>=minimumReturn and result['maxDrawdownPct']<=10 and result['trades']>=2 and result['liquidations']==0
    ranked = sorted(results, key=lambda row: row['calibration']['stress']['returnPct'] if row['calibration']['stress']['returnPct'] is not None else -1e9, reverse=True)
    chosen = next((row for row in ranked if all(passes(result) for result in row['calibration'].values())), None)
    if chosen:
        for period in ('validation','retrospective'):
            chosen[period] = {scenario: replay(index,history,*periods[period],chosen['policy'],friction) for scenario,friction in scenarios.items()}
        qualified = all(passes(result, 1. if period=='retrospective' else .5) for period in ('calibration','validation','retrospective') for result in chosen[period].values())
    else:
        qualified = False
        chosen = ranked[0]
        for period in ('validation','retrospective'):
            chosen[period] = {scenario: replay(index,history,*periods[period],chosen['policy'],friction) for scenario,friction in scenarios.items()}
    report = dict(qualified=qualified, selection='Single policy chosen on stressed calibration only; minimum 0.5% each half-year, 1% in 2026 Jan-Nov; 2 closed pairs minimum per period, <=10% max close drawdown, no potential liquidation', assets=assets, periods=periods, scenarios=scenarios, spotFee=spotFee, perpFee=perpFee, spotBudget=spotBudget, marginBudget=marginBudget, policyCount=len(policies), candidate=chosen, calibrationResults=[dict(policy=row['policy'], normal={key:value for key,value in row['calibration']['normal'].items() if key!='tradeDetails'}, stress={key:value for key,value in row['calibration']['stress'].items() if key!='tradeDetails'}) for row in ranked])
    pathlib.Path('fundingCarryResults.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    print(json.dumps({key:value for key,value in report.items() if key not in ('calibrationResults','candidate')},indent=2))
    print(json.dumps({key:({scenario:{metric:value for metric,value in result.items() if metric!='tradeDetails'} for scenario,result in values.items()} if key!='policy' else values) for key,values in chosen.items()},indent=2))

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--directory', type=pathlib.Path, default=pathlib.Path('carryData'))
    run(parser.parse_args().directory)
