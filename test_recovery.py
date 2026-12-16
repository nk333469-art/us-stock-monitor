import datetime as dt
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
import monitor as m

class Recovery(unittest.TestCase):
    def test_backfill_without_duplicate_or_lookahead(self):
        calls = []
        dates = []
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 16, 2, tzinfo=tz)
        class Fake:
            def get(self, path, **params):
                if 'tickers' in path:
                    dates.append(params['date'])
                    return dict(results=[dict(ticker='AAA', type='CS', primary_exchange='XNAS')])
                date = path.split('/')[-1]
                calls.append(date)
                price = 100 if date == '2026-12-15' else 10
                return dict(results=[dict(T=t, c=price, h=price, v=10)
                                    for t in [*m.SECTOR_ETFS,'AAA']])
        with tempfile.TemporaryDirectory() as tmp, patch.object(m,'API',Fake), patch.object(m.dt,'datetime',Clock), patch('sys.argv',['monitor','--catch-up','--output',tmp]), redirect_stdout(io.StringIO()):
            root = Path(tmp)
            for d in m.pending(root,dt.date(2026,12,15)):
                if d.day in (3,11,15): continue
                folder = root / d.isoformat()
                folder.mkdir()
                for name in m.REPORTS:
                    (folder/name).write_text(m.json.dumps(dict(session_date=folder.name)))
            m.main()
            self.assertEqual(dates,['2026-12-15','2026-12-03','2026-12-11'])
            self.assertEqual(len(calls),len(set(calls)))
            for date in dates:
                self.assertTrue(m.complete_report(root/date))
                with (root/date/'all_stocks.csv').open(encoding='utf-8-sig') as f:
                    self.assertEqual(next(m.csv.DictReader(f))['high_52w'],str(date=='2026-12-15'))
            m.main()
            self.assertEqual(len(dates),3)
            (root/dates[1]/'summary.md').unlink()
            self.assertEqual(m.pending(root,dt.date(2026,12,15)),[dt.date(2026,12,3)])
