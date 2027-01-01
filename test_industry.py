import csv
import datetime as dt
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import zipfile

import industry
import monitor
import earnings_flat

class IndustryTest(unittest.TestCase):
    def setUp(self):
        industry._FAILED.clear()

    def test_as_of_and_issuer(self):
        day = dt.date(2026,12,30)
        records = [
            (1,'2026-09-02','3674'), (1,'2026-12-30','2834'), (1,'2027-01-01','7372'),
            (2,'2026-09-01','2086'), (2,'2026-09-01','2080'),
            (3,'2026-09-03','2834'),
        ]
        rows = [{'ticker':t,'sector':'既存テーマ'} for t in ('X','B','C','D')]
        universe = {'X':{'cik':'0000000001'},'B':{'cik':'2'},'C':{'cik':'3'},'D':{}}
        self.assertEqual(industry.attach_industries(rows,universe,day,records),2)
        self.assertEqual(rows[0]['sic_code'],'3674')
        self.assertIn('SEMICONDUCTORS',rows[0]['industry'])
        self.assertEqual(rows[1]['industry'],'Unclassified')
        self.assertEqual(rows[2]['sic_code'],'2834')
        self.assertEqual(rows[3]['industry'],'Unclassified')
        self.assertTrue(all(r['sector']=='既存テーマ' for r in rows))
        # Never use a filing from the target date, or from the future.
        self.assertEqual(rows[0]['industry_filed'],'2026-09-02')

    def test_public_archive_cache_and_access_denial(self):
        day=dt.date(2026,12,30)
        calls=[]
        def fake(url,path):
            calls.append(url)
            if '2026q3' in url:
                with zipfile.ZipFile(path,'w') as z:
                    z.writestr('sub.txt','cik\tsic\tfiled\n123\t3674\t20260901\n123\t3674\t20260901\n456\t100\t20260803\n')
            else:
                raise HTTPError(url,403,'denied',{},io.BytesIO())
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            records,meta=industry.load_records(path,day,download=fake)
            self.assertEqual(len(calls),2)
            self.assertEqual(len(records),2)
            self.assertIn((456,'2026-08-03','0100'),records)
            self.assertEqual(meta['quarters_loaded'],['2026q3'])
            self.assertTrue((path/'2026q3.json').exists())
            records2,meta2=industry.load_records(path,day,download=fake)
            self.assertEqual(records2,[list(x) for x in records])
            self.assertEqual(meta2['quarters_loaded'],['2026q3'])
            self.assertEqual(calls.count(industry.SEC_BASE+'2026q3.zip'),1)
            self.assertEqual(len(calls),2)

    def test_group_counts_and_unknown_excluded_from_ranking(self):
        rows=[dict(ticker=str(i),sic_code='3674' if i<6 else '',industry='Semiconductors' if i<6 else 'Unclassified',
                   change_pct=i,up_2pct=i>=2,high_52w=False) for i in range(9)]
        events=[dict(ticker='0',candidate=True),dict(ticker='6',candidate=True),
                dict(ticker='1',candidate=False)]
        groups,top=industry.summarize(rows,events,{'0','1','2','6'})
        self.assertEqual(len(groups),2)
        self.assertEqual(len(top),1)
        self.assertEqual(top[0]['rank'],1)
        self.assertEqual(top[0]['pullback_share_pct'],33.33)
        self.assertEqual(top[0]['median_change_pct'],2.5)

    def test_build_report_outputs(self):
        from types import SimpleNamespace
        day=dt.date(2026,12,30)
        class Fake:
            def get(self,url,**params):
                return {'results':[dict(ticker='X',name='Company',type='CS',primary_exchange='XNAS',cik='123'),
                                   dict(ticker='Y',name='Company2',type='CS',primary_exchange='XNYS')]}
        def daily(d):
            bars={t:dict(c=100,h=102,v=100) for t in ('X','Y','SPY',*monitor.SECTOR_ETFS)}
            if d==day:
                bars['X']['c']=103
            return bars
        with tempfile.TemporaryDirectory() as tmp, patch.object(industry,'load_records',return_value=([(123,'2026-09-01','3674')], {'quarters_loaded':['2026q3'],'quarters_unavailable':{}})):
            root=Path(tmp)
            sectors=root/'sectors.csv'
            sectors.write_text('ticker,sector\nX,Custom theme\n')
            args=SimpleNamespace(output=tmp,sectors=str(sectors))
            monitor.build_report(args,day,Fake(),daily,{day.isoformat():daily(day)})
            folder=root/day.isoformat()
            self.assertTrue(monitor.complete_report(folder))
            with (folder/'all_stocks.csv').open(encoding='utf-8-sig') as f:
                rows={r['ticker']:r for r in csv.DictReader(f)}
            self.assertEqual(rows['X']['sector'],'Custom theme')
            self.assertEqual(rows['X']['sic_code'],'3674')
            self.assertEqual(rows['X']['up_2pct'],'True')
            self.assertEqual(rows['Y']['industry'],'Unclassified')
            meta=json.loads((folder/'run.json').read_text())
            self.assertEqual(meta['industry']['coverage_pct'],50)
            self.assertEqual(meta['sector_classified'],1)
            self.assertTrue((folder/'industry_summary.csv').exists())
            self.assertEqual(meta['pullbacks']['eligible'],2)
            self.assertTrue(meta['rotation']['windows']['252']['sector_ranking_complete'])
            with (folder/'stock_relative.csv').open(encoding='utf-8-sig') as f:
                stock_rel={r['ticker']:r for r in csv.DictReader(f)}
            self.assertEqual(float(stock_rel['X']['relative_spy_pp_20d']),3.0)
            (folder/'rotation_watch.csv').unlink()
            self.assertFalse(monitor.complete_report(folder))

    def test_daily_and_earnings_outputs_preserve_rules(self):
        day=dt.date(2026,12,30)
        # Complete 56-session history with a rising SMA50, 10% pullback.
        dates=[day-dt.timedelta(days=i) for i in range(55,-1,-1)]
        history={d.isoformat():{'X':{'c':(100 if i<5 else 110 if i<55 else 99),
                                       'h':111,'v':100}} for i,d in enumerate(dates)}
        history[dates[-2].isoformat()]['X']['c']=110
        row={'ticker':'X','change_pct':-10,'up_2pct':False,'high_52w':False,
             'sic_code':'3674','industry':'Semiconductors','industry_filed':'2026-09-01',
             'industry_source':'SEC FSDS','industry_cik':'1'}
        eligible=set()
        original,_=monitor.pullback_stats(history,day.isoformat(),[{'ticker':'X','change_pct':-10}])
        stats,events=monitor.pullback_stats(history,day.isoformat(),[row],eligible)
        self.assertEqual(original,stats)
        self.assertEqual(stats['candidates'],1)
        self.assertEqual(events[0]['sic_code'],'3674')
        self.assertEqual(eligible,{'X'})
        stock=dict(row,sector='Existing',close=99)
        sessions=[(day,{'X':99}), (day-dt.timedelta(days=20),{'X':99})]
        assessed=earnings_flat.assess(stock,sessions,'good',{})
        self.assertEqual(assessed['status'],'flat')
        self.assertEqual(assessed['sic_code'],'3674')

if __name__=='__main__':
    unittest.main()
