"""独立した好決算・横ばいスクリーナー v1。python earnings_flat.py
MASSIVE_API_KEY は monitor と共通。SEC の公開一括ファイルを一時保存する。
既存の reports/ は読み取り専用。判定日より後に提出された数値を使わない。
"""
import csv
from collections import Counter
from datetime import date, timedelta
import json
from pathlib import Path
import os
import shutil
import tempfile
import time
import urllib.request
from urllib.error import HTTPError
import zipfile

from monitor import API, complete_report

REVENUE = ('RevenueFromContractWithCustomerExcludingAssessedTax',
           'Revenues', 'SalesRevenueNet', 'RevenueFromContractWithCustomerIncludingAssessedTax')
OPERATING = 'OperatingIncomeLoss'
FIELDS = ['date','ticker','status','sector','close','close_20d_ago','return_20d_pct',
          'filed','form','period_end','sales_yoy_pct','operating_margin_pct',
          'margin_change_pt','sec_url','sales_tag']
VERSION = 'v1'


def prices(day, api):
    # Same retrieval basis on both ends, even after splits. Require all intervening prices.
    sessions = []
    for offset in range(45):
        d = day - timedelta(days=offset)
        if d.weekday() >= 5:
            continue
        result = api.get('/v2/aggs/grouped/locale/us/market/stocks/' + d.isoformat(),
                         adjusted='true', include_otc='false')
        bars = result.get('results', [])
        if not bars:
            if offset == 0 or result.get('resultsCount') != 0:
                raise ValueError(f'Missing market data {d}')
            continue
        closes = {b['T']: b['c'] for b in bars if (b.get('c') or 0) > 0}
        if 'SPY' not in closes:
            raise ValueError(f'Incomplete market data {d}')
        sessions.append((d, closes))
        if len(sessions) == 21:
            return sessions
    raise ValueError('Need 21 market sessions')


def financials(doc, day):
    """Compare periods within one accession. 10-K is always annual, never called Q4."""
    facts = doc.get('facts', {}).get('us-gaap', {})
    filings = {}
    for tag, fact in facts.items():
        for unit, values in fact.get('units', {}).items():
            for x in values:
                if x['form'] not in ('10-Q','10-K','10-Q/A','10-K/A'):
                    continue
                if not day.isoformat() >= x['filed'] >= (day-timedelta(days=45)).isoformat():
                    continue
                k = (x['filed'], x['accn'], x['form'])
                filing = filings.setdefault(k, {'end':'', 'items':{}})
                filing['end'] = max(filing['end'], x['end'])
                if unit == 'USD' and 'start' in x and tag in (*REVENUE, OPERATING):
                    filing['items'].setdefault((x['start'], x['end']), {}).setdefault(tag,set()).add(x['val'])
    if not filings:
        return 'no_recent_us_gaap', {}
    filed, acc, form = max(filings)
    filing = filings[filed, acc, form]
    end = filing['end']
    info = dict(filed=filed, form=form, period_end=end,
                sec_url=f"https://www.sec.gov/Archives/edgar/data/{int(doc['cik'])}/{acc.replace('-','')}/{acc}-index.html")
    if filed == day.isoformat():
        return 'await_next_session', info
    if form.endswith('/A') or not 0 <= (day-date.fromisoformat(end)).days <= 145:
        return 'review_filing', info
    low, high = (350,380) if form=='10-K' else (80,100)
    periods = {e: vals for (s,e),vals in filing['items'].items()
               if low <= (date.fromisoformat(e)-date.fromisoformat(s)).days+1 <= high}
    prev = [e for e in periods if 350 <= (date.fromisoformat(end)-date.fromisoformat(e)).days <= 380]
    if end not in periods or len(prev)!=1:
        return 'missing_period', info
    a,b = periods[end], periods[prev[0]]
    for tag in REVENUE:
        if all(len(p.get(t,()))==1 for p in (a,b) for t in (tag,OPERATING)):
            sales, old = next(iter(a[tag])), next(iter(b[tag]))
            if min(sales,old)<=0:
                continue
            margin = 100*next(iter(a[OPERATING]))/sales
            delta = margin-100*next(iter(b[OPERATING]))/old
            growth = 100*(sales-old)/old
            info.update(sales_tag=tag, sales_yoy_pct=round(growth,4),
                        operating_margin_pct=round(margin,4), margin_change_pt=round(delta,4))
            good = growth>=10 and margin>0 and delta>=3-1e-10
            return ('good' if good else 'below_threshold'), info
    return 'missing_comparable_usd', info


def assess(stock, sessions, status, info):
    ticker = stock['ticker']
    row = dict(date=sessions[0][0].isoformat(), ticker=ticker, sector=stock['sector'], **info)
    closes = [bars.get(ticker) for _, bars in sessions]
    if not all(closes):
        return dict(row, status='price_history_missing')
    if abs(closes[0]-float(stock['close'])) > 0.001*closes[0]:
        return dict(row, status='price_mismatch')
    change = 100*(closes[0]-closes[-1])/closes[-1]
    if status=='good':
        status = 'flat' if abs(change)<=5 else ('up' if change>5 else 'down')
    return dict(row, status=status, close=closes[0], close_20d_ago=closes[-1],
                return_20d_pct=round(change,4))


def download(url, path):
    contact = os.getenv('SEC_USER_AGENT','').strip() or 'nk333469-art US Stock Monitor nk333469-art@users.noreply.github.com'
    print('Fetching',url,flush=True)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent':contact})
            with urllib.request.urlopen(req, timeout=180) as response, path.open('wb') as out:
                shutil.copyfileobj(response, out)
            return
        except HTTPError as exc:
            if exc.code in (403,404,429) or attempt==2:
                raise
            time.sleep(20)
        except OSError:
            if attempt==2:
                raise
            time.sleep(15*(attempt+1))


def scan(stocks, sessions, folder):
    # Use the same point-in-time reference table as the price scanner in production.
    if (folder/'ids.json').exists():
        ids = json.loads((folder/'ids.json').read_text())
    else:
        tickers = folder/'tickers.json'
        download('https://www.sec.gov/files/company_tickers.json', tickers)
        ids = {r['ticker']:int(r['cik_str']) for r in json.loads(tickers.read_bytes()).values()}
    archive = folder/'facts.zip'
    if not archive.exists():
        download('https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip', archive)
    cache = {}
    rows = []
    with zipfile.ZipFile(archive) as z:
        members = {Path(name).name:name for name in z.namelist()}
        for stock in stocks:
            cik = ids.get(stock['ticker']) or ids.get(stock['ticker'].replace('.','-'))
            if cik not in cache:
                key = members.get(f'CIK{cik:010d}.json') if cik else None
                cache[cik] = financials(json.loads(z.read(key)), sessions[0][0]) if key else ('no_sec_match',{})
            rows.append(assess(stock,sessions,*cache[cik]))
    if not any('sales_yoy_pct' in r for r in rows):
        raise RuntimeError('No comparable SEC data. No report published.')
    return rows


def publish(rows, sessions, root):
    day = sessions[0][0].isoformat()
    target = root/day
    target.mkdir(parents=True, exist_ok=True)
    picks = sorted([r for r in rows if r['status']=='flat'], key=lambda r:-r['margin_change_pt'])
    for name, data in [('all.csv',rows),('candidates.csv',picks)]:
        with (target/name).open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream,fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(data)
    counts = Counter(r['status'] for r in rows)
    eligible = sum(counts[k] for k in ('flat','up','down','below_threshold'))
    lines = [f'# 好決算・横ばい {day}（{VERSION}）','',
             f'全{len(rows)}銘柄中、判定可能 {eligible}、横ばい候補 **{len(picks)}**、好決算で上昇 {counts["up"]}、下落 {counts["down"]}。',
             '',f'米国の直近45暦日以内の提出分。提出当日は保留。10-Qは単独四半期、10-Kは通期。前年同期比で売上+10%以上、営業黒字、営業利益率+3pt以上。',
             f'{sessions[-1][0]} から {day} の分割調整終値で±5%以内。期間中の変動幅や決算直後の値動きは条件外。受注・市場予想・一時利益は未判定。',
             '', '営業利益率の改善幅順。全候補は candidates.csv、除外理由は all.csv。','',
             '|銘柄|提出日|比較|売上前年比|営業利益率|改善幅|20日騰落|','|---|---|---|---:|---:|---:|---:|']
    for r in picks[:50]:
        period = '通期' if r['form']=='10-K' else '四半期'
        lines.append(f"|[{r['ticker']}]({r['sec_url']})|{r['filed']}|{period}|{r['sales_yoy_pct']:+.1f}%|{r['operating_margin_pct']:.1f}%|{r['margin_change_pt']:+.1f}pt|{r['return_20d_pct']:+.2f}%|")
    lines.extend(['','判定内訳（未取得はゼロ補完なし）','']+[f'- {k} {v}' for k,v in sorted(counts.items())])
    report = '\n'.join(lines)+'\n'
    (target/'README.md').write_text(report,encoding='utf-8')
    (root/'README.md').write_text(f'[最新の判定結果 {day}]({day}/)\n\n'+report,encoding='utf-8')
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as f:
            f.write(report)


def main():
    folder = max(p for p in Path('reports').glob('????-??-??') if complete_report(p))
    root = Path('earnings_flat')
    if (root/folder.name/'README.md').exists():
        print('Already processed',folder.name)
        return
    with (folder/'all_stocks.csv').open(encoding='utf-8-sig') as stream:
        stocks = list(csv.DictReader(stream))
    if not stocks or any(s['date']!=folder.name for s in stocks):
        raise ValueError('Invalid universe')
    api = API()
    with tempfile.TemporaryDirectory() as tmp:
        folder_tmp = Path(tmp)
        archive = folder_tmp/'facts.zip'
        try:
            download('https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip', archive)
            if not zipfile.is_zipfile(archive):
                raise ValueError('Invalid EDGAR archive')
        except HTTPError as exc:
            if exc.code not in (403,404):
                raise
            # The separate official JSON API exposes the same Company Facts.
            print('Bulk unavailable, checking data.sec.gov',flush=True)
            sample = folder_tmp/'sample.json'
            download('https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json',sample)
            if not json.loads(sample.read_bytes()).get('facts'):
                raise ValueError('Invalid SEC response')
            archive.unlink(missing_ok=True)
        ids = {}
        url = '/v3/reference/tickers'
        params = dict(market='stocks', locale='us', active='true',date=folder.name,limit=1000)
        while url:
            page = api.get(url, **params)
            for item in page.get('results',[]):
                if item.get('cik'):
                    ids[item['ticker']] = int(item['cik'])
            url, params = page.get('next_url'), {}
        if not ids:
            raise RuntimeError('No CIK mapping')
        (folder_tmp/'ids.json').write_text(json.dumps(ids))
        sessions = prices(date.fromisoformat(folder.name),api)
        if not archive.exists():
            # Sequential requests, no more than 4/s. Stop on access/rate errors.
            with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
                for cik in sorted({ids[s['ticker']] for s in stocks if s['ticker'] in ids}):
                    key = f'CIK{cik:010d}.json'
                    time.sleep(0.26)
                    try:
                        download('https://data.sec.gov/api/xbrl/companyfacts/'+key,sample)
                    except HTTPError as exc:
                        if exc.code==404:
                            continue
                        raise
                    z.write(sample,key)
        rows = scan(stocks,sessions,folder_tmp)
    publish(rows,sessions,root)


if __name__=='__main__':
    main()
