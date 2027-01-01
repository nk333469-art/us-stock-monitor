"""Descriptive multi-horizon relative strength from existing adjusted daily bars.

Excess return is a percentage-point difference, NOT regression alpha or beta
adjustment. No additional network calls or trading rules.
"""
from collections import defaultdict
from math import isfinite
from statistics import median

HORIZONS = (5, 20, 60, 252)
MIN_PEERS = 5
MIN_COVERAGE = 0.50
BENCHMARK = 'SPY'
SECTOR_FIELDS = ['date','sessions','anchor_date','sector','etf','return_pct',
                 'spy_return_pct','relative_spy_pp','rank']
INDUSTRY_FIELDS = ['date','sessions','anchor_date','sic_code','industry','observed',
                   'eligible','coverage_pct','median_return_pct','spy_return_pct',
                   'relative_spy_pp','above_spy','above_spy_pct','rank']
STOCK_FIELDS = ['date','ticker','sic_code','industry'] + [
    f'{name}_{n}d' for n in HORIZONS
    for name in ('return_pct','relative_spy_pp','relative_industry_pp')]
WATCH_FIELDS = ['date','level','code','name'] + [
    f'relative_spy_pp_{n}d' for n in HORIZONS
] + ['short_turn','medium_turn']


def price(history, day, ticker):
    value = history[day].get(ticker, {}).get('c')
    return value if isinstance(value, (float,int)) and not isinstance(value,bool) and isfinite(value) and value>0 else None


def returns(history, dates, ticker):
    """Exact common session endpoints, require complete intervening prices."""
    result = {}
    if not dates:
        return result
    latest = price(history, dates[-1], ticker)
    if latest is None:
        return result
    # Traverse once, and never skip missing prices or compress the window.
    for offset, day in enumerate(reversed(dates[-(max(HORIZONS)+1):])):
        old = price(history, day, ticker)
        if old is None:
            break
        if offset in HORIZONS:
            value = 100*(latest / old - 1)
            if isfinite(value):
                result[offset] = value
    return result


def fmt(value):
    return '' if value is None else round(value,6)


def excess(value, benchmark):
    return value-benchmark if value is not None and benchmark is not None else None


def analyze(history, target, stocks, sector_etfs):
    # Only observed market sessions, do not use any data after the report date.
    dates = sorted(d for d,bars in history.items() if bars and d<=target)
    if not dates or dates[-1]!=target:
        raise ValueError('Rotation target session unavailable')
    anchors = {n:dates[-n-1] if len(dates)>n else '' for n in HORIZONS}
    benchmark = returns(history,dates,BENCHMARK)
    etf_returns = {t:returns(history,dates,t) for t in sector_etfs}
    stock_returns = {s['ticker']:returns(history,dates,s['ticker']) for s in stocks}
    groups = defaultdict(list)
    names = {}
    for stock in stocks:
        code = stock.get('sic_code','')
        groups[code].append(stock['ticker'])
        names[code] = stock.get('industry','Unclassified') or 'Unclassified'

    sectors, industries, watch = [], [], []
    peer_medians = {}
    series = defaultdict(dict)
    meta_windows = {}
    for n in HORIZONS:
        spy = benchmark.get(n)
        sr, ir = [], []
        for ticker, sector in sector_etfs.items():
            value = etf_returns[ticker].get(n)
            relative = excess(value,spy)
            sr.append(dict(date=target,sessions=n,anchor_date=anchors[n],
                           sector=sector,etf=ticker,return_pct=fmt(value),
                           spy_return_pct=fmt(spy),relative_spy_pp=fmt(relative),rank=''))
            if relative is not None:
                series[('sector',ticker,sector)][n] = relative
        sector_complete = bool(sr) and all(r['relative_spy_pp']!='' for r in sr)
        # No partial sector rankings.
        if sector_complete:
            for rank,r in enumerate(sorted(sr,key=lambda r:(-r['relative_spy_pp'],r['etf'])),1):
                r['rank']=rank
        sectors.extend(sorted(sr,key=lambda r:(r['rank'] or 999,r['etf'])))
        for code,tickers in groups.items():
            values = [stock_returns[t][n] for t in tickers if n in stock_returns[t]]
            eligible = len(values)
            coverage = eligible/len(tickers)
            middle = median(values) if values else None
            relative = excess(middle,spy)
            above = sum(v>spy for v in values) if spy is not None and values else None
            rankable = bool(code) and eligible>=MIN_PEERS and coverage>=MIN_COVERAGE
            # Keep raw medians for unclassified or under-covered groups but never
            # present those medians as a valid peer benchmark.
            if rankable:
                peer_medians[(code,n)] = middle
                if relative is not None:
                    series[('industry',code,names[code])][n] = relative
            ir.append(dict(date=target,sessions=n,anchor_date=anchors[n],sic_code=code,
                           industry=names[code],observed=len(tickers),eligible=eligible,
                           coverage_pct=round(100*coverage,2),median_return_pct=fmt(middle),
                           spy_return_pct=fmt(spy),relative_spy_pp=fmt(relative),
                           above_spy='' if above is None else above,
                           above_spy_pct='' if above is None else round(100*above/eligible,2),
                           rank=''))
        rankable_groups = [r for r in ir if (r['sic_code'],n) in peer_medians
                           and r['relative_spy_pp']!='']
        for rank,r in enumerate(sorted(rankable_groups,key=lambda r:(-r['relative_spy_pp'],r['sic_code'])),1):
            r['rank']=rank
        industries.extend(sorted(ir,key=lambda r:(r['rank'] or 99999,r['sic_code'])))
        meta_windows[str(n)] = dict(anchor_date=anchors[n] or None,
                                    spy_return_pct=fmt(spy) if spy is not None else None,
                                    sector_ranking_complete=sector_complete,
                                    classified_ranked_industries=len(rankable_groups),
                                    stocks_eligible=sum(n in v for v in stock_returns.values()))

    individual = []
    for stock in stocks:
        ticker,code = stock['ticker'],stock.get('sic_code','')
        row = dict(date=target,ticker=ticker,sic_code=code,
                   industry=stock.get('industry','Unclassified'))
        for n in HORIZONS:
            val = stock_returns[ticker].get(n)
            row[f'return_pct_{n}d'] = fmt(val)
            row[f'relative_spy_pp_{n}d'] = fmt(excess(val,benchmark.get(n)))
            row[f'relative_industry_pp_{n}d'] = fmt(excess(val,peer_medians.get((code,n))))
        individual.append(row)

    for (level,code,name), values in series.items():
        # Overlapping horizons are a watch flag, not a confirmed reversal.
        permitted = lambda n: n in values and (level!='sector' or meta_windows[str(n)]['sector_ranking_complete'])
        short = permitted(5) and permitted(20) and values[5]>0>=values[20]
        medium = permitted(20) and permitted(60) and values[20]>0>=values[60]
        if short or medium:
            row = dict(date=target,level=level,code=code,name=name,
                       short_turn=short,medium_turn=medium)
            row.update({f'relative_spy_pp_{n}d':fmt(values.get(n)) for n in HORIZONS})
            watch.append(row)
    watch.sort(key=lambda r:(r['level'],r['code']))
    meta = dict(version=1,benchmark=BENCHMARK,horizons=list(HORIZONS),
                min_industry_peers=MIN_PEERS,min_industry_coverage_pct=100*MIN_COVERAGE,
                windows=meta_windows,watch_count=len(watch))
    return sectors, industries, individual, watch, meta


def save(output, history, target, stocks, sector_etfs, write_csv):
    sectors, industries, individual, watch, meta = analyze(history,target,stocks,sector_etfs)
    for filename,rows,fields in (
        ('sector_relative.csv',sectors,SECTOR_FIELDS),
        ('industry_relative.csv',industries,INDUSTRY_FIELDS),
        ('stock_relative.csv',individual,STOCK_FIELDS),
        ('rotation_watch.csv',watch,WATCH_FIELDS),
    ):
        write_csv(output/filename,rows,fields)
    with (output/'summary.md').open('a',encoding='utf-8') as f:
        f.write('\n## 期間別の相対強度（価格騰落率、SPY対比）\n\n')
        f.write('SPYとの差はパーセントポイント（pp）。配当・リスク調整なし。'
                '業種中央値は当日の観測銘柄のみ（5銘柄以上かつ期間データ充足率50%以上を順位対象）。\n\n')
        f.write('| 期間 | SPY | 首位セクター（相対） | 首位業種（相対・有効数） |\n')
        f.write('|---:|---:|---|---|\n')
        for n in HORIZONS:
            b = meta['windows'][str(n)]['spy_return_pct']
            sector = next((r for r in sectors if r['sessions']==n and r['rank']==1),None)
            ind = next((r for r in industries if r['sessions']==n and r['rank']==1),None)
            b_text = f'{b:+.2f}%' if b is not None else '未判定'
            s_text = f"{sector['sector']} {sector['relative_spy_pp']:+.2f}pp" if sector else '未判定'
            i_text = f"{ind['industry']} {ind['relative_spy_pp']:+.2f}pp / {ind['eligible']}" if ind else '未判定'
            f.write(f'|{n}営業日|{b_text}|{s_text}|{i_text}|\n')
        f.write(f'\n相対強度の短中期転換候補 {len(watch)} 件（5日がプラス・20日が非プラス、または20日がプラス・60日が非プラス）。'
                '確定したトレンド転換や売買シグナルではありません。詳細は rotation_watch.csv。\n')
    return meta
