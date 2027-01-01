import datetime as dt
import tempfile
import unittest
from pathlib import Path
import csv

import rotation
from monitor import write_csv


class RotationTest(unittest.TestCase):
    def setUp(self):
        self.days = [(dt.date(2026,1,1)+dt.timedelta(days=i)).isoformat() for i in range(254)]
        self.target = self.days[-2]
        self.etfs = {'A':'A sector','B':'B sector'}
        self.stocks = [dict(ticker=f'X{i}',sic_code='3674',industry='Semi') for i in range(6)]
        self.stocks += [dict(ticker=f'Y{i}',sic_code='2834',industry='Pharma') for i in range(4)]
        self.stocks += [dict(ticker='Z',sic_code='',industry='Unclassified')]
        self.history = {}
        for day in self.days:
            self.history[day] = {t:{'c':100.0} for t in ('SPY','A','B',*(s['ticker'] for s in self.stocks))}
        # A had a negative 20-day relative return but a positive 5-day return.
        self.history[self.days[-7]]['A']['c']=80
        self.history[self.target]['A']['c']=90
        self.history[self.target]['B']['c']=110
        for i in range(6):
            self.history[self.target][f'X{i}']['c']=100+2*i
        self.history[self.target]['Z']['c']=150
        self.history[self.days[-1]]['SPY']['c']=1000 # ignored future price

    def results(self):
        return rotation.analyze(self.history,self.target,self.stocks,self.etfs)

    def test_exact_anchors_and_relative_returns(self):
        sectors, industries, stock, watch, meta = self.results()
        a = {r['sessions']:r for r in sectors if r['etf']=='A'}
        self.assertEqual(a[5]['anchor_date'],self.days[-7])
        self.assertEqual(a[5]['return_pct'],12.5)
        self.assertEqual(a[5]['relative_spy_pp'],12.5)
        self.assertEqual(a[20]['relative_spy_pp'],-10)
        self.assertEqual(a[252]['anchor_date'],self.days[0])
        self.assertEqual(meta['windows']['252']['spy_return_pct'],0)
        self.assertTrue(next(r for r in watch if r['code']=='A')['short_turn'])
        self.assertEqual(a[5]['rank'],1)
        self.assertEqual(a[20]['rank'],2)
        by_stock={r['ticker']:r for r in stock}
        self.assertEqual(by_stock['X5']['relative_industry_pp_5d'],5)
        self.assertEqual(by_stock['X5']['relative_spy_pp_5d'],10)
        self.assertEqual(by_stock['Z']['relative_industry_pp_5d'],'')

    def test_industry_breadth_and_minimum_sample(self):
        _, industries, _, _, _ = self.results()
        groups={r['sic_code']:r for r in industries if r['sessions']==5}
        self.assertEqual(groups['3674']['median_return_pct'],5)
        self.assertEqual(groups['3674']['above_spy'],5)
        self.assertEqual(groups['3674']['above_spy_pct'],83.33)
        self.assertEqual(groups['3674']['rank'],1)
        self.assertEqual(groups['2834']['rank'],'')
        self.assertEqual(groups['']['rank'],'')

    def test_missing_spy_or_prices_never_fill_or_shift(self):
        del self.history[self.days[-4]]['SPY']
        del self.history[self.days[-3]]['X1']
        del self.history[self.days[-4]]['X2']
        sectors, industries, stock, watch, meta = self.results()
        self.assertFalse(meta['windows']['5']['sector_ranking_complete'])
        self.assertEqual(watch,[])
        a=next(r for r in sectors if r['sessions']==5 and r['etf']=='A')
        self.assertEqual(a['return_pct'],12.5)
        self.assertEqual(a['relative_spy_pp'],'')
        self.assertEqual(a['rank'],'')
        semi=next(r for r in industries if r['sessions']==5 and r['sic_code']=='3674')
        self.assertEqual(semi['eligible'],4)
        self.assertEqual(semi['rank'],'')
        x1=next(r for r in stock if r['ticker']=='X1')
        self.assertEqual(x1['return_pct_5d'],'')
        x5=next(r for r in stock if r['ticker']=='X5')
        self.assertEqual(x5['relative_industry_pp_5d'],'')

    def test_sector_partial_rank_and_insufficient_history(self):
        del self.history[self.days[-22]]['B']
        sectors, _, _, _, meta=self.results()
        self.assertFalse(meta['windows']['20']['sector_ranking_complete'])
        self.assertTrue(meta['windows']['5']['sector_ranking_complete'])
        limited={d:self.history[d] for d in self.days[-7:-1]}
        sectors,_,_,_,meta=rotation.analyze(limited,self.target,self.stocks,self.etfs)
        self.assertEqual(meta['windows']['20']['anchor_date'],None)
        self.assertTrue(all(r['return_pct']=='' and r['rank']=='' for r in sectors if r['sessions']==20))

    def test_low_coverage_not_ranked_even_with_five(self):
        for i in range(6,12):
            self.stocks.append(dict(ticker=f'X{i}',sic_code='3674',industry='Semi'))
        del self.history[self.days[-4]]['X0']
        _, industries, stock, _,_ = self.results()
        semi=next(r for r in industries if r['sessions']==5 and r['sic_code']=='3674')
        self.assertEqual(semi['eligible'],5)
        self.assertEqual(semi['coverage_pct'],41.67)
        self.assertEqual(semi['rank'],'')
        self.assertEqual(next(r for r in stock if r['ticker']=='X5')['relative_industry_pp_5d'],'')

    def test_save(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'summary.md').touch()
            meta=rotation.save(root,self.history,self.target,self.stocks,self.etfs,write_csv)
            with (root/'sector_relative.csv').open(encoding='utf-8-sig') as f:
                self.assertEqual(len(list(csv.DictReader(f))),8)
            with (root/'stock_relative.csv').open(encoding='utf-8-sig') as f:
                self.assertEqual(len(list(csv.DictReader(f))),len(self.stocks))
            self.assertIn('252営業日',(root/'summary.md').read_text())
            self.assertGreaterEqual(meta['watch_count'],1)


if __name__=='__main__':
    unittest.main()
