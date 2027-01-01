"""Independent industry classification using public SEC SIC data, not Finviz/GICS.

CIKs come from the dated Massive universe. Quarterly SEC submission data
supply the SIC assigned as of the filing date. Never apply a future filing
or guess a ticker's industry. The compact public SEC cache is kept under
reports/_industry_cache so the existing workflow reuses successful downloads.
"""
import csv
from collections import defaultdict
from datetime import date
import io
import json
import os
from pathlib import Path
import shutil
from statistics import median
import tempfile
import urllib.request
from urllib.error import HTTPError
import zipfile

SEC_BASE = 'https://www.sec.gov/files/dera/data/financial-statement-data-sets/'
SEC_TITLES = Path(__file__).with_name('sic_titles.csv')
INDUSTRY_FIELDS = ['sic_code', 'industry', 'industry_source', 'industry_filed', 'industry_cik']
UNKNOWN = 'Unclassified'
MIN_RANK_OBSERVED = 5
MAX_QUARTERS = 5
_FAILED = {}


def normalized_cik(value):
    try:
        return int(value) if int(value) > 0 else None
    except (ValueError, TypeError):
        return None


def normalized_sic(value):
    s = str(value or '').strip()
    return s.zfill(4) if s.isascii() and s.isdecimal() and 0 < int(s) < 10000 else ''


def quarter_names(target):
    """Only quarters that finished before the session's calendar quarter."""
    index = target.year * 4 + (target.month - 1) // 3 - 1
    return [f'{i // 4}q{i % 4 + 1}' for i in range(index, index - MAX_QUARTERS, -1)]


def parse_sub(archive):
    """Extract only public identifiers, SIC codes and filing dates."""
    records = set()
    with zipfile.ZipFile(archive) as z:
        members = [n for n in z.namelist() if Path(n).name.lower() == 'sub.txt']
        if len(members) != 1:
            raise ValueError('Missing or ambiguous SEC sub.txt')
        with z.open(members[0]) as raw, io.TextIOWrapper(raw, encoding='utf-8-sig', errors='replace', newline='') as stream:
            reader = csv.DictReader(stream, delimiter='\t')
            if not {'cik','sic','filed'} <= set(reader.fieldnames or ()):
                raise ValueError('Invalid SEC SUB schema')
            for row in reader:
                cik, sic, filed = normalized_cik(row['cik']), normalized_sic(row['sic']), row['filed']
                try:
                    filed = date(int(filed[:4]), int(filed[4:6]), int(filed[6:8])).isoformat()
                except (TypeError, ValueError, IndexError):
                    continue
                if cik and sic:
                    records.add((cik, filed, sic))
    if not records:
        raise ValueError('Empty SEC SIC dataset')
    return sorted(records)


def download_zip(url, path):
    identity = os.getenv('SEC_USER_AGENT', '').strip() or 'nk333469-art US Stock Monitor nk333469-art@users.noreply.github.com'
    req = urllib.request.Request(url, headers={'User-Agent': identity})
    with urllib.request.urlopen(req, timeout=90) as response, path.open('wb') as out:
        shutil.copyfileobj(response, out, length=1024*1024)


def load_records(cache, target, download=download_zip):
    """Use immutable quarter snapshots; failure never stops the price scan."""
    records = []
    loaded, failed = [], {}
    blocked = any(status in ('403','429') for status in _FAILED.values())
    for quarter in quarter_names(target):
        path = cache / (quarter + '.json')
        try:
            if path.is_file():
                data = json.loads(path.read_text(encoding='utf-8'))
                if data.get('quarter') != quarter or not data.get('records'):
                    raise ValueError('Invalid SEC cache')
                quarter_records = data['records']
            else:
                if blocked or quarter in _FAILED:
                    failed[quarter] = _FAILED.get(quarter, 'not_retried_this_run')
                    continue
                with tempfile.TemporaryDirectory() as tmp:
                    archive = Path(tmp) / 'sec.zip'
                    print(f'Fetching SEC industry data {quarter}', flush=True)
                    download(SEC_BASE + quarter + '.zip', archive)
                    quarter_records = parse_sub(archive)
                cache.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix('.tmp')
                temporary.write_text(json.dumps({'quarter':quarter,'records':quarter_records}, separators=(',',':')), encoding='utf-8')
                temporary.replace(path)
            records.extend(quarter_records)
            loaded.append(quarter)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, zipfile.BadZipFile) as exc:
            status = getattr(exc, 'code', type(exc).__name__)
            failed[quarter] = str(status)
            _FAILED[quarter] = str(status)
            print(f'::warning::Industry data {quarter} unavailable ({status})', flush=True)
            # Respect rate limits/access denials; do not try more uncached files.
            if isinstance(exc, HTTPError) and exc.code in (403, 429):
                blocked = True
    return records, {'quarters_loaded':loaded, 'quarters_unavailable':failed}


def select_sic(records, target):
    """Latest strictly earlier filing per issuer; conflicting same-date SICs stay unknown."""
    latest = {}
    for cik, filed, sic in records:
        cik, sic = normalized_cik(cik), normalized_sic(sic)
        try:
            filing = date.fromisoformat(filed)
        except (ValueError, TypeError):
            continue
        if not cik or not sic or filing >= target:
            continue
        prior = latest.get(cik)
        if prior is None or filing > prior[0]:
            latest[cik] = (filing, {sic})
        elif filing == prior[0]:
            prior[1].add(sic)
    return {cik:(filing.isoformat(), next(iter(codes))) for cik,(filing,codes) in latest.items() if len(codes)==1}


def attach_industries(rows, universe, target, records):
    with SEC_TITLES.open(encoding='utf-8-sig', newline='') as f:
        titles = {r['sic_code']:r['industry'] for r in csv.DictReader(f)}
    lookup = select_sic(records, target)
    classified = 0
    for row in rows:
        cik = normalized_cik(universe.get(row['ticker'], {}).get('cik'))
        matched = lookup.get(cik)
        if matched:
            filed, sic = matched
            row.update(sic_code=sic, industry=titles.get(sic, 'SIC '+sic),
                       industry_source='SEC FSDS', industry_filed=filed,
                       industry_cik=str(cik))
            classified += 1
        else:
            row.update(sic_code='', industry=UNKNOWN, industry_source='',
                       industry_filed='', industry_cik=str(cik) if cik else '')
    return classified


def copy_fields(row):
    return {field:row.get(field, UNKNOWN if field=='industry' else '') for field in INDUSTRY_FIELDS}


def summarize(rows, events, eligible_tickers):
    groups = defaultdict(list)
    candidates = {r['ticker'] for r in events if r['candidate']}
    for row in rows:
        groups[row.get('sic_code','')].append(row)
    summary = []
    for code, group in groups.items():
        eligible = sum(r['ticker'] in eligible_tickers for r in group)
        count = sum(r['ticker'] in candidates for r in group)
        changes = [r['change_pct'] for r in group]
        summary.append(dict(sic_code=code, industry=group[0].get('industry',UNKNOWN),
                            observed=len(group), median_change_pct=round(median(changes),6),
                            up_2pct=sum(r['up_2pct'] for r in group),
                            high_52w=sum(r['high_52w'] for r in group),
                            pullback_eligible=eligible, pullback_candidates=count,
                            pullback_share_pct=round(100*count/eligible,2) if eligible else '',
                            rank=''))
    summary.sort(key=lambda r:(-r['median_change_pct'],r['sic_code']))
    ranked = [r for r in summary if r['sic_code'] and r['observed']>=MIN_RANK_OBSERVED]
    for i,r in enumerate(ranked,1):
        r['rank']=i
    return summary, ranked[:10]
