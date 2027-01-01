"""独立した好決算・横ばいスクリーナー v2。python earnings_flat.py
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

from monitor import API, complete_report, write_csv
import industry

REVENUE = ('RevenueFromContractWithCustomerExcludingAssessedTax',
           'Revenues', 'SalesRevenueNet', 'RevenueFromContractWithCustomerIncludingAssessedTax')
OPERATING = 'OperatingIncomeLoss'
FIELDS = ['date','ticker','status','sector','close','close_20d_ago','return_20d_pct',
          'filed','form','period_end','sales_yoy_pct','operating_margin_pct',
          'margin_change_pt','sec_url','sales_tag'] + industry.INDUSTRY_FIELDS
VERSION = 'v2'
MIN_SALES_YOY = 15


class ScreenAPI(API):
    """Respect the shared Massive quota and retry only temporary 429 responses."""
    def get(self, path, **params):
        for attempt in range(4):
            try:
                return super().get(path, **params)
            except HTTPError as exc:
                if exc.code != 429 or attempt == 3:
                    raise
                retry_after = (exc.headers or {}).get('Retry-After', '').strip()
                delay = 65 * (2 ** attempt)
                if retry_after.isdecimal():
                    delay = max(delay, int(retry_after))
                elif retry_after:
                    from email.utils import parsedate_to_datetime
                    try:
                        delay = max(delay, int(parsedate_to_datetime(retry_after).timestamp() - time.time()) + 1)
                    except (TypeError, ValueError, OverflowError):
                        pass
                exc.close()
                print(f'Massive 429: waiting {delay}s before retry {attempt+1}/3', flush=True)
                time.sleep(delay)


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
            good = growth>=MIN_SALES_YOY and margin>0 and delta>=3-1e-10
            return ('good' if good else 'below_threshold'), info
    return 'missing_comparable_usd', info


def assess(stock, sessions, status, info):
    ticker = stock['ticker']
    row = dict(date=sessions[0][0].isoformat(), ticker=ticker, sector=stock['sector'],
               **industry.copy_fields(stock), **info)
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


def from_member(raw, cik, day):
    # The ZIP member name already matched the dated ticker-to-CIK mapping.
    try:
        doc = json.loads(raw)
        embedded = doc.get('cik')
        if embedded not in (None,'') and int(embedded) != cik:
            return 'cik_mismatch', {}
        doc['cik'] = cik
        return financials(doc, day)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return 'invalid_sec_record', {}


def scan(stocks, sessions, folder):
    ids = json.loads((folder/'ids.json').read_text())
    archive = folder/'facts.zip'
    cache = {}
    rows = []
    with zipfile.ZipFile(archive) as z:
        members = {Path(name).name:name for name in z.namelist()}
        for stock in stocks:
            cik = ids.get(stock['ticker']) or ids.get(stock['ticker'].replace('.','-'))
            if cik not in cache:
                key = members.get(f'CIK{cik:010d}.json') if cik else None
                cache[cik] = from_member(z.read(key), cik, sessions[0][0]) if key else ('no_sec_match',{})
            rows.append(assess(stock,sessions,*cache[cik]))
    if not any('sales_yoy_pct' in r for r in rows):
        raise RuntimeError('No comparable SEC data. No report published.')
    return rows


def income_fallback(api, day):
    """Massive standardised statements. Only pair dates from a common filing."""
    by_ticker = {}
    for mode in ('quarterly','annual'):
        url = '/stocks/financials/v1/income-statements'
        params = {'filing_date.gte':(day-timedelta(days=45)).isoformat(),
                  'filing_date.lte':day.isoformat(),'timeframe':mode,'limit':5000}
        while url:
            page = api.get(url,**params)
            for item in page.get('results',[]):
                if item.get('timeframe')!=mode or not item.get('period_end'):
                    continue
                filed = item['filing_date']
                for t in item.get('tickers') or []:
                    by_ticker.setdefault(t,{}).setdefault((filed,mode,item['cik']),{})[item['period_end']] = item
            url,params=page.get('next_url'),{}
    result = {}
    for t,groups in by_ticker.items():
        key = max(groups,key=lambda k:(max(groups[k]),k[0],k[1]=='annual'))
        filed,mode,cik=key
        periods=groups[key]
        end=max(periods)
        if not 0 <= (day-date.fromisoformat(end)).days <= 145:
            continue
        doc={'cik':cik,'facts':{'us-gaap':{}}}
        for tag,name in [('Revenues','revenue'),(OPERATING,'operating_income')]:
            values=[]
            for e,item in periods.items():
                if item.get(name) is None:
                    continue
                start=date.fromisoformat(e)-timedelta(days=90 if mode=='quarterly' else 364)
                values.append(dict(start=start.isoformat(),end=e,form='10-Q' if mode=='quarterly' else '10-K',
                                   val=item[name],filed=filed,accn='standardized'))
            doc['facts']['us-gaap'][tag]={'units':{'USD':values}}
        if not any(item.get('operating_income') is not None and item.get('revenue') is not None
                   for e,item in periods.items() if e==end):
            continue
        status,info=financials(doc,day)
        info.update(sec_url=f'https://www.sec.gov/edgar/browse/?CIK={int(cik)}',
                    form='annual' if mode=='annual' else 'quarterly',sales_tag='Massive/revenue')
        result[t]=(status,info)
    return result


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
    if rows:
        groups = {}
        for r in rows:
            code = r.get('sic_code','')
            counts_by_code = groups.setdefault(code, Counter())
            counts_by_code[r['status']] += 1
        summary = []
        for code, counts_by_code in sorted(groups.items()):
            label = next(r.get('industry',industry.UNKNOWN) for r in rows if r.get('sic_code','')==code)
            summary.append(dict(sic_code=code, industry=label, observed=sum(counts_by_code.values()),
                                eligible=sum(counts_by_code[k] for k in ('flat','up','down','below_threshold')),
                                flat=counts_by_code['flat'], up=counts_by_code['up'], down=counts_by_code['down']))
        write_csv(target/'industry_summary.csv', summary, list(summary[0]))
    counts = Counter(r['status'] for r in rows)
    eligible = sum(counts[k] for k in ('flat','up','down','below_threshold'))
    lines = [f'# 好決算・横ばい {day}（{VERSION}）','',
             f'全{len(rows)}銘柄中、判定可能 {eligible}、横ばい候補 **{len(picks)}**、好決算で上昇 {counts["up"]}、下落 {counts["down"]}。',
             '',f'米国の直近45暦日以内の提出分。提出当日は保留。10-Qは単独四半期、10-Kは通期。前年同期比で売上+{MIN_SALES_YOY}%以上、営業黒字、営業利益率+3pt以上。',
             f'{sessions[-1][0]} から {day} の分割調整終値で±5%以内。期間中の変動幅や決算直後の値動きは条件外。受注・市場予想・一時利益は未判定。',
             '', f'業種分類（SEC SIC）: {sum(bool(r.get("sic_code")) for r in rows)}/{len(rows)} 銘柄。業種別の内訳は industry_summary.csv。',
             '', '営業利益率の改善幅順。全候補は candidates.csv、除外理由は all.csv。','',
             '|銘柄|業種（SIC）|提出日|比較|売上前年比|営業利益率|改善幅|20日騰落|','|---|---|---|---|---:|---:|---:|---:|']
    for r in picks[:50]:
        period = '通期' if r['form'] in ('10-K','annual') else '四半期'
        lines.append(f"|[{r['ticker']}]({r['sec_url']})|{r.get('industry',industry.UNKNOWN)}|{r['filed']}|{period}|{r['sales_yoy_pct']:+.1f}%|{r['operating_margin_pct']:.1f}%|{r['margin_change_pt']:+.1f}pt|{r['return_20d_pct']:+.2f}%|")
    if any(r.get('sales_tag')=='Massive/revenue' for r in rows):
        lines.insert(2,'決算はMassive標準化データ。提出日は比較値を含む最新提出日。リンクは発行会社別。')
    lines.extend(['','判定内訳（未取得はゼロ補完なし）','']+[f'- {k} {v}' for k,v in sorted(counts.items())])
    report = '\n'.join(lines)+'\n'
    (target/'README.md').write_text(report,encoding='utf-8')
    (root/'README.md').write_text(f'[最新の判定結果 {day}]({day}/)\n\n'+report,encoding='utf-8')
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as f:
            f.write(report)


def screen_day(folder, root, api):
    with (folder/'all_stocks.csv').open(encoding='utf-8-sig') as stream:
        stocks = list(csv.DictReader(stream))
    if not stocks or any(s['date']!=folder.name for s in stocks):
        raise ValueError('Invalid universe')
    with tempfile.TemporaryDirectory() as tmp:
        folder_tmp = Path(tmp)
        archive = folder_tmp/'facts.zip'
        day = date.fromisoformat(folder.name)
        try:
            download('https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip',archive)
            if not zipfile.is_zipfile(archive):
                raise ValueError('Invalid EDGAR archive')
        except (OSError,ValueError) as exc:
            print('::warning::SEC bulk unavailable',type(exc).__name__,flush=True)
            archive.unlink(missing_ok=True)
        if archive.exists():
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
            sessions = prices(day,api)
            rows = scan(stocks,sessions,folder_tmp)
        else:
            try:
                stats = income_fallback(api,day)
            except (OSError,RuntimeError) as exc:
                print('::warning::Massive financials unavailable',getattr(exc,'code',type(exc).__name__))
                stats = {}
            sessions = prices(day,api)
            rows = [assess(stock,sessions,*stats.get(stock['ticker'],('no_comparable_filing',{})))
                    for stock in stocks]
            if not any('sales_yoy_pct' in r for r in rows):
                target=root/folder.name
                target.mkdir(parents=True,exist_ok=True)
                selected=[r for r in rows if 'return_20d_pct' in r and
                          abs(r['close']-r['close_20d_ago'])*100 <= 5*r['close_20d_ago']]
                with (target/'price_only.csv').open('w',encoding='utf-8-sig',newline='') as f:
                    writer=csv.DictWriter(f,fieldnames=FIELDS)
                    writer.writeheader()
                    for r in selected:
                        writer.writerow(dict(r,status='earnings_unavailable'))
                note=(f'# {day} {VERSION} 決算判定保留（好決算候補数は未算出）\n\n'
                      f'売上前年比+{MIN_SALES_YOY}%以上などの決算条件は未判定。全{len(stocks)}銘柄、うち20営業日の株価のみで±5%以内 {len(selected)}銘柄。'
                      f' [株価だけの一覧]({day}/price_only.csv) は好決算リストではありません。\n')
                (root/'README.md').write_text(note,encoding='utf-8')
                print('::warning::Price-only report. Earnings unavailable.')
                if os.getenv('GITHUB_STEP_SUMMARY'):
                    with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:
                        f.write(note)
                return
    (root/folder.name/'price_only.csv').unlink(missing_ok=True)
    publish(rows,sessions,root)


def complete_screen(folder):
    # A price-only fallback must stay eligible for a later retry.
    return all((folder/name).is_file() and (folder/name).stat().st_size
               for name in ('README.md', 'all.csv', 'candidates.csv'))


def main(reports=Path('reports'), root=Path('earnings_flat')):
    # v2 started on Dec 21. Only consider actual completed trading sessions.
    sessions = sorted(p for p in reports.glob('????-??-??')
                      if p.name >= '2026-12-21' and complete_report(p))
    missing = [p for p in sessions if not complete_screen(root/p.name)]
    if not missing:
        print('No missing earnings reports')
        return
    # Leave headroom for rate limits within the 60-minute job. Process the
    # latest session first and drain older gaps in chronological order.
    if missing[-1] == sessions[-1]:
        missing.insert(0, missing.pop())
    api = ScreenAPI()
    for i, folder in enumerate(missing[:2]):
        print('Screening', folder.name, flush=True)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                stage = Path(tmp)
                screen_day(folder, stage, api)
                result = stage/folder.name
                if not complete_screen(result) and not (result/'price_only.csv').exists():
                    raise ValueError('Incomplete earnings output')
                target = root/folder.name
                target.mkdir(parents=True, exist_ok=True)
                for path in result.iterdir():
                    shutil.copyfile(path, target/path.name)
                if complete_screen(result):
                    (target/'price_only.csv').unlink(missing_ok=True)
                if folder == sessions[-1]:
                    shutil.copyfile(stage/'README.md', root/'README.md')
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
            if not i:
                raise
            # Preserve the first result for the workflow's subsequent save step.
            print(f'::warning::Retry {folder.name} next run ({type(exc).__name__})')


if __name__=='__main__':
    main()
