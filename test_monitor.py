import datetime as dt
import unittest
from monitor import analyze, rank_sectors, save_sector_reports, SECTOR_ETFS
import tempfile
from pathlib import Path
import csv

class ScreeningTest(unittest.TestCase):
    def test_threshold_high_tie_ipo_and_missing_previous(self):
        target = dt.date(2026, 11, 30)
        history = {}
        for offset in range(380, -1, -1):
            day = target - dt.timedelta(days=offset)
            if day.weekday() < 5:
                history[day.isoformat()] = {'A': {'c':100, 'h':102, 'v':100}, 'B': {'c':100, 'h':102, 'v':100}}
        latest = history[target.isoformat()]
        latest['A'] = {'c':102, 'h':103, 'v':200}
        latest['B'] = {'c':101, 'h':102, 'v':100}
        latest['IPO'] = {'c':110, 'h':110, 'v':100}
        previous = sorted(history)[-2]
        history[previous]['IPO'] = {'c':100, 'h':100, 'v':100}
        latest['MISSING'] = {'c':110, 'h':110, 'v':100}
        rows = {r['ticker']:r for r in analyze(history, {x:{} for x in latest}, target.isoformat())}
        self.assertTrue(rows['A']['up_2pct'])
        self.assertTrue(rows['A']['high_52w'])
        self.assertEqual(rows['A']['volume_ratio_20d'], 2)
        self.assertFalse(rows['B']['high_52w'])
        self.assertFalse(rows['IPO']['history_complete'])
        self.assertFalse(rows['IPO']['high_52w'])
        self.assertNotIn('MISSING', rows)

    def test_stale_data_rejected(self):
        with self.assertRaises(ValueError):
            analyze({'2026-11-25':{'A':{}}, '2026-11-27':{'A':{}}}, {}, '2026-11-30')

    def test_sector_ranking_and_positive_only(self):
        prior = {ticker: {'c': 100} for ticker in SECTOR_ETFS}
        current = {ticker: {'c': 95 + i} for i, ticker in enumerate(SECTOR_ETFS)}
        history = {'2026-11-27': prior, '2026-11-30': current}
        ranked, missing = rank_sectors(history, '2026-11-30')
        self.assertFalse(missing)
        self.assertEqual(ranked[0]['etf'], 'XLU')
        self.assertEqual(ranked[0]['change_pct'], 5)
        self.assertEqual(ranked[-1]['change_pct'], -5)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            save_sector_reports(out, history, '2026-11-30')
            with (out/'sector_top10.csv').open(encoding='utf-8-sig') as f:
                self.assertEqual(len(list(csv.DictReader(f))), 10)
            with (out/'sector_gainers_top10.csv').open(encoding='utf-8-sig') as f:
                self.assertEqual(len(list(csv.DictReader(f))), 5)
            del current['XLK']
            save_sector_reports(out, history, '2026-11-30')
            with (out/'sector_top10.csv').open(encoding='utf-8-sig') as f:
                self.assertEqual(list(csv.DictReader(f)), [])

if __name__ == '__main__':
    unittest.main()
