"""Offline regression checks. python check_earnings_flat.py"""
import unittest
from unittest.mock import patch
import earnings_flat as ef
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import zipfile


class TestScreen(unittest.TestCase):
    def setUp(self):
        self.day = date(2026,12,21)
        self.stock = dict(ticker='TEST', sector='Unclassified', close=105)
        self.sessions = [(self.day,{'TEST':105})]+[(date(2026,11,20),{'TEST':100}) for _ in range(20)]
        self.facts = {}
        self.doc = dict(cik=123, facts={'us-gaap':self.facts})
        for tag,values in [('Revenues',[1000,1150]), ('OperatingIncomeLoss',[100,149.5])]:
            self.facts[tag] = {'units':{'USD':[dict(form='10-Q',filed='2026-11-10',accn='123-00',
                start=f'{year}-07-01',end=f'{year}-09-30',val=v) for year,v in zip([2025,2026],values)]}}

    def result(self):
        return ef.assess(self.stock,self.sessions,*ef.financials(self.doc,self.day))

    def test_sales_cutoff(self):
        self.facts['OperatingIncomeLoss']['units']['USD'][1]['val'] = 160
        for sales,expected in [(1149.9,'below_threshold'),(1150,'flat'),(1150.1,'flat')]:
            with self.subTest(sales=sales):
                self.facts['Revenues']['units']['USD'][1]['val'] = sales
                self.assertEqual(self.result()['status'],expected)

    def test_boundary(self):
        for c,expected in [(105,'flat'),(95,'flat'),(105.01,'up'),(94.99,'down')]:
            self.stock['close']=self.sessions[0][1]['TEST']=c
            self.assertEqual(self.result()['status'],expected)
        self.sessions[2][1].clear()
        self.assertEqual(self.result()['status'],'price_history_missing')

    def test_filing_dates(self):
        self.assertEqual(ef.financials(self.doc,date(2026,11,9))[0],'no_recent_us_gaap')
        self.assertEqual(ef.financials(self.doc,date(2026,11,10))[0],'await_next_session')
        self.assertEqual(ef.financials(self.doc,date(2026,12,26))[0],'no_recent_us_gaap')

    def test_missing_and_losses(self):
        vals = self.facts['OperatingIncomeLoss']['units']['USD']
        vals[0]['val'],vals[1]['val']=-200,-10
        self.assertEqual(self.result()['status'],'below_threshold')
        vals.pop()
        self.assertEqual(self.result()['status'],'missing_comparable_usd')
        self.assertNotIn('sales_yoy_pct',self.result())

    def test_annual_and_ytd(self):
        for f in self.facts.values():
            for x in f['units']['USD']:
                x['start']=x['start'][:4]+'-01-01'
        self.assertEqual(self.result()['status'],'missing_period')
        for f in self.facts.values():
            for x in f['units']['USD']:
                x.update(form='10-K',start=str(int(x['end'][:4])-1)+'-10-01')
        self.assertEqual(self.result()['status'],'flat')

    def test_massive(self):
        class Fake:
            def get(self,url,**kw):
                if kw['timeframe']=='annual':
                    return {'results':[]}
                return {'results':[dict(cik='123',tickers=['TEST'],timeframe='quarterly',
                      period_end=f'{y}-09-30',filing_date='2026-11-10',revenue=sales,
                      operating_income=op) for y,sales,op in [(2025,1000,100),(2026,1150,149.5)]]}
        self.assertEqual(ef.income_fallback(Fake(),self.day)['TEST'][0],'good')

    @patch.object(ef, 'ScreenAPI')
    @patch.object(ef, 'complete_report', return_value=True)
    def test_backfill_preserves_latest(self, complete, api):
        with TemporaryDirectory() as tmp, patch.dict('os.environ', GITHUB_STEP_SUMMARY=''):
            reports, root = Path(tmp)/'reports', Path(tmp)/'out'
            for day in ('2026-12-18','2026-12-21','2026-12-22','2026-12-23'):
                (reports/day).mkdir(parents=True)
            def fake(folder, stage, client):
                sessions = [(date.fromisoformat(folder.name), {})] + self.sessions[1:]
                ef.publish([dict(self.result(),date=folder.name)], sessions, stage)
            with patch.object(ef, 'screen_day', side_effect=fake) as screen:
                ef.main(reports, root)
                self.assertEqual([c.args[0].name for c in screen.call_args_list],
                                 ['2026-12-23','2026-12-21'])
                latest = (root/'README.md').read_bytes()
                self.assertIn(b'2026-12-23', latest)
                gap = root/'2026-12-22'
                gap.mkdir()
                (gap/'price_only.csv').touch()
                (gap/'README.md').write_text('partial')
                ef.main(reports, root)
                self.assertTrue(ef.complete_screen(gap))
                self.assertFalse((gap/'price_only.csv').exists())
                self.assertEqual((root/'README.md').read_bytes(), latest)
                ef.main(reports, root)
                self.assertEqual(screen.call_count, 3)
                self.assertFalse((root/'2026-12-18').exists())

    def test_bulk(self):
        def fake(url,path):
            if path.suffix=='.zip':
                with zipfile.ZipFile(path,'w') as z:
                    z.writestr('CIK0000000123.json',json.dumps(self.doc))
            else:
                path.write_text('{"0":{"ticker":"TEST","cik_str":123}}')
        with TemporaryDirectory() as tmp, patch.object(ef,'download',fake):
            root=Path(tmp)
            (root/"ids.json").write_text('{"TEST":123}')
            fake("",root/"facts.zip")
            rows=ef.scan([self.stock],self.sessions,root)
            with patch.dict('os.environ',GITHUB_STEP_SUMMARY=''):
                ef.publish(rows,self.sessions,root)
            self.assertIn('売上+15%以上',(root/'README.md').read_text())
            self.assertIn('[TEST]',(root/'README.md').read_text())
            self.assertTrue((root/str(self.day)/'candidates.csv').exists())


if __name__=='__main__':
    unittest.main()
