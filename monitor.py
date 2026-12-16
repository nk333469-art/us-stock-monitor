"""US stock daily scanner. Python 3.10+, standard library only."""
import argparse
import csv
import datetime as dt
import json
import os
from pathlib import Path
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

BASE = 'https://api.massive.com'
SECTOR_ETFS = {
    'XLC': 'コミュニケーション・サービス', 'XLY': '一般消費財',
    'XLP': '生活必需品', 'XLE': 'エネルギー', 'XLF': '金融',
    'XLV': 'ヘルスケア', 'XLI': '資本財・サービス', 'XLB': '素材',
    'XLRE': '不動産', 'XLK': '情報技術', 'XLU': '公益事業',
}
RANK_FIELDS = ['date', 'rank', 'sector', 'etf', 'change_pct', 'close', 'previous_close']

def rank_sectors(history, target):
    dates = sorted(d for d, bars in history.items() if bars and d <= target)
    if len(dates) < 2 or dates[-1] != target:
        raise ValueError('Sector target session unavailable')
    today, previous = history[target], history[dates[-2]]
    ranked, missing = [], []
    for ticker, sector in SECTOR_ETFS.items():
        current, prev = today.get(ticker), previous.get(ticker)
        if not current or not prev or prev.get('c', 0) <= 0 or current.get('c', 0) <= 0:
            missing.append(ticker)
            continue
        ranked.append(dict(date=target, sector=sector, etf=ticker,
                           change_pct=(current['c']/prev['c']-1)*100,
                           close=current['c'], previous_close=prev['c']))
    ranked.sort(key=lambda r: (-r['change_pct'], r['etf']))
    for position, row in enumerate(ranked, 1):
        row['rank'] = position
        row['change_pct'] = round(row['change_pct'], 6)
    return ranked, missing

def save_sector_reports(output, history, target):
    ranked, missing = rank_sectors(history, target)
    # Never publish a top-ten label when the eleven-sector comparison is incomplete.
    top = ranked[:10] if not missing else []
    gainers = [r for r in ranked if r['change_pct'] > 0][:10] if not missing else []
    write_csv(output / 'sector_all.csv', ranked, RANK_FIELDS)
    write_csv(output / 'sector_top10.csv', top, RANK_FIELDS)
    write_csv(output / 'sector_gainers_top10.csv', gainers, RANK_FIELDS)
    lines = [f'# 米国株 セクター順位 — {target}（米国市場日）', '',
             'S&P 500の11セクターを代表するETFの前営業日終値比。分割調整済、配当込みリターンではありません。', '',
             '全米株の業種平均や資金流入額ではありません。', '']
    if missing:
        lines += ['データ不足のためランキングは未確定。欠測ETF: ' + ', '.join(missing)]
    else:
        lines += ['## 騰落率 上位10（下落を含む）', '', '| 順位 | セクター | ETF | 前日比 |', '|---:|---|---|---:|']
        for row in top:
            lines.append(f"| {row['rank']} | {row['sector']} | {row['etf']} | {row['change_pct']:+.2f}% |")
        lines += ['', f'上昇セクター: {sum(r["change_pct"] > 0 for r in ranked)}/11。上昇のみのCSVは最大10件（足りない日は水増ししません）。']
    text = '\n'.join(lines) + '\n'
    (output / 'summary.md').write_text(text, encoding='utf-8')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as stream:
            stream.write(text)
    return missing

class API:
    def __init__(self):
        self.key = os.environ.get('MASSIVE_API_KEY')
        if not self.key:
            raise SystemExit('Set MASSIVE_API_KEY in the execution environment; do not paste it into chat.')
        self.last = 0

    def get(self, path, **params):
        url = path if path.startswith('https://') else BASE + path
        if urllib.parse.urlparse(url).netloc != 'api.massive.com':
            raise RuntimeError('Unexpected API host')
        if params:
            url += ('&' if '?' in url else '?') + urllib.parse.urlencode(params)
        time.sleep(max(0, 12.5 - (time.monotonic() - self.last)))
        self.last = time.monotonic()
        request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + self.key})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.load(response)
        if data.get('status') not in ('OK', 'DELAYED'):
            raise RuntimeError('API response was not successful; no report published')
        return data

def analyze(history, universe, target, sectors=None):
    sectors = sectors or {}
    dates = sorted(d for d, bars in history.items() if bars and d <= target)
    if len(dates) < 2 or dates[-1] != target:
        raise ValueError('Target session unavailable; refusing a stale report')
    previous = history[dates[-2]]
    cutoff = dt.date.fromisoformat(target) - dt.timedelta(weeks=52)
    prior_dates = [d for d in dates[:-1] if dt.date.fromisoformat(d) >= cutoff]
    rows = []
    for ticker, meta in universe.items():
        today = history[target].get(ticker)
        prev = previous.get(ticker)
        if not today or not prev or prev.get('c', 0) <= 0:
            continue
        observations = [(d, history[d][ticker]) for d in prior_dates if ticker in history[d]]
        # Conservative: do not label recently listed or incomplete histories as 52-week highs.
        complete = bool(observations) and dt.date.fromisoformat(observations[0][0]) <= cutoff + dt.timedelta(days=7) and len(observations) >= 240
        high = max((b['h'] for _, b in observations), default=0)
        recent = [history[d][ticker]['v'] for d in dates[:-1][-20:] if ticker in history[d]]
        avg = sum(recent) / 20 if len(recent) == 20 else 0
        change = (today['c'] / prev['c'] - 1) * 100
        rows.append(dict(date=target, ticker=ticker, name=meta.get('name', ''),
                         sector=sectors.get(ticker, 'Unclassified'), close=today['c'],
                         change_pct=round(change, 6), up_2pct=change >= 2 - 1e-9,
                         high_52w=complete and today['h'] > high,
                         history_complete=complete, prior_52w_high=high or '',
                         volume=today['v'], volume_ratio_20d=round(today['v']/avg, 3) if avg else '',
                         dollar_volume_estimate=round(today['c']*today['v'], 2)))
    return sorted(rows, key=lambda r: r['change_pct'], reverse=True)

def write_csv(path, rows, fields):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)

REPORTS = ('all_stocks.csv', 'signals.csv', 'sector_all.csv', 'sector_top10.csv',
           'sector_gainers_top10.csv', 'sectors.csv', 'summary.md', 'run.json')

def complete_report(folder):
    try:
        return (all((folder / f).stat().st_size for f in REPORTS)
                and json.loads((folder / 'run.json').read_text())['session_date'] == folder.name)
    except (OSError, ValueError, KeyError, TypeError):
        return False

def pending(root, yesterday):
    start = max(dt.date(2026, 11, 30), yesterday - dt.timedelta(days=29))
    dates = [start + dt.timedelta(days=i) for i in range((yesterday-start).days+1)]
    missing = [d for d in dates if d.weekday() < 5 and not complete_report(root / d.isoformat())]
    return missing[-1:] + missing[:-1]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', help='US session date YYYY-MM-DD; default previous New York calendar day')
    parser.add_argument('--output', default='reports')
    parser.add_argument('--sectors', help='Optional CSV: ticker,sector (maintained separately)')
    parser.add_argument('--catch-up', action='store_true', help='Fill missing weekdays in the last 30 days')
    args = parser.parse_args()
    if args.date and args.catch_up:
        parser.error('Choose either --date or --catch-up')
    target = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(ZoneInfo('America/New_York')).date() - dt.timedelta(days=1)
    if target >= dt.datetime.now(ZoneInfo('America/New_York')).date():
        raise SystemExit('Only completed prior US dates are accepted')
    api = API()
    grouped = '/v2/aggs/grouped/locale/us/market/stocks/'
    def daily(day):
        data = api.get(grouped + day.isoformat(), adjusted='true', include_otc='false')
        return {b['T']: b for b in data.get('results', [])}
    dates = pending(Path(args.output), target) if args.catch_up else [target]
    history = {}
    saved = 0
    for day in dates:
        key = day.isoformat()
        if key not in history:
            history[key] = daily(day)
        if not history[key]:
            print(f'{key}: no data, retry on next catch-up')
            continue
        print(f'Processing {key}', flush=True)
        build_report(args, day, api, daily, history)
        saved += 1
        if saved >= 4:
            break
    print(f'Saved {saved} reports')

def build_report(args, target, api, daily, history):
    universe = {}
    url = '/v3/reference/tickers'
    params = dict(market='stocks', locale='us', active='true', date=target.isoformat(), limit=1000)
    while url:
        page = api.get(url, **params)
        for item in page.get('results', []):
            if item.get('type') in ('CS', 'ADRC') and item.get('primary_exchange') in ('XNYS', 'XNAS', 'XASE'):
                universe[item['ticker']] = item
        url, params = page.get('next_url'), {}
    if not universe:
        raise RuntimeError('Empty stock universe')
    # Re-fetch each run so split-adjusted historical prices share a current basis.
    start = target - dt.timedelta(days=380)
    day = start
    count = 0
    while day < target:
        if day.weekday() < 5 and day.isoformat() not in history:
            history[day.isoformat()] = daily(day)
            count += 1
            if count % 25 == 0:
                print(f'Loaded {count} historical dates', flush=True)
        day += dt.timedelta(days=1)
    # Limit each run to its original historical window, excluding later sessions.
    history = {d: bars for d, bars in history.items() if start.isoformat() <= d <= target.isoformat()}
    sectors = {}
    if args.sectors:
        with open(args.sectors, encoding='utf-8-sig') as stream:
            sectors = {r['ticker']: r['sector'] for r in csv.DictReader(stream)}
    rows = analyze(history, universe, target.isoformat(), sectors)
    if not rows:
        raise RuntimeError('No usable rows; no report published')
    output = Path(args.output) / target.isoformat()
    output.mkdir(parents=True, exist_ok=True)
    missing_sector_etfs = save_sector_reports(output, history, target.isoformat())
    write_csv(output / 'all_stocks.csv', rows, list(rows[0]))
    selected = [r for r in rows if r['up_2pct'] or r['high_52w']]
    write_csv(output / 'signals.csv', selected, list(rows[0]))
    summaries = []
    for sector in sorted({r['sector'] for r in rows}):
        group = [r for r in rows if r['sector'] == sector]
        summaries.append(dict(sector=sector, observed=len(group), up_2pct=sum(r['up_2pct'] for r in group),
                              up_2pct_share=round(sum(r['up_2pct'] for r in group)/len(group), 4),
                              high_52w=sum(r['high_52w'] for r in group)))
    write_csv(output / 'sectors.csv', summaries, list(summaries[0]))
    metadata = dict(session_date=target.isoformat(), source='Massive adjusted daily aggregates',
                    universe=len(universe), observed=len(rows), skipped=len(universe)-len(rows),
                    signals=len(selected), incomplete_history=sum(not r['history_complete'] for r in rows),
                    sector_classified=sum(r['sector'] != 'Unclassified' for r in rows),
                    missing_sector_etfs=missing_sector_etfs,
                    sector_ranking_complete=not missing_sector_etfs,
                    generated_at=dt.datetime.now(dt.timezone.utc).isoformat())
    (output / 'run.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    print(json.dumps(metadata, indent=2))

if __name__ == '__main__':
    main()
