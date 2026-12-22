import unittest
from datetime import datetime
from close_kr import chart,session,KST
class CloseTest(unittest.TestCase):
 def test_delayed(self):
  dates=['2026-12-22','2026-12-21','2026-12-18']
  self.assertEqual(session(datetime(2026,12,22,9,10,tzinfo=KST),dates),'2026-12-21')
  self.assertEqual(session(datetime(2026,12,22,15,32,tzinfo=KST),dates),'2026-12-22')
 def test_regular_only(self):
  def b(t,p,v):return dict(localDateTime='20261221'+t,currentPrice=p,openPrice=p,highPrice=p,lowPrice=p,accumulatedTradingVolume=v)
  bars=[b('090000',100,10),b('153000',110,30),b('180000',140,60)]
  self.assertEqual(chart(bars,'20261221',110),[100,110,100,110,30,3200])
  self.assertIsNone(chart(bars,'20261221',140))
if __name__=='__main__':unittest.main()
