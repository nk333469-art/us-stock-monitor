import unittest
from monitor import pullback_stats

class Pullbacks(unittest.TestCase):
    def test_boundaries_overlap_and_exclusions(self):
        prices = {'new': [100,95], 'stay': [85,90], 'exit': [94,98],
                  'deep': [100,84], 'flat': [100,92], 'ipo': [100,94]}
        rows = [dict(ticker=t,change_pct=(b/a-1)*100) for t,(a,b) in prices.items()]
        history = {i:{t:dict(c=([110 if t=='flat' else 70]*6+[100]*48+pair)[i])
                      for t,pair in prices.items()} for i in range(56)}
        del history[0]['ipo']
        history[56] = {'new':dict(c=200)}
        stats, events = pullback_stats(history,55,rows)
        self.assertEqual(stats, dict(version=1, eligible=5, excluded=1, candidates=2,
            share_pct=40, new_candidates=1, prior_candidates=2, rebounds=2))
        self.assertEqual([e['ticker'] for e in events], ['new','stay','exit'])
        self.assertIsNone(pullback_stats(history,54,rows)[0]['candidates'])
