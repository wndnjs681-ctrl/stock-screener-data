"""Capture KRX close separately from delayed daily files. No API credentials."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
from pathlib import Path
import csv,gzip,json,time,requests,threading,os
KST=timezone(timedelta(hours=9))
def now():return datetime.now(KST)
def get(url,encoding='utf8'):
 for attempt in range(3):
  try:
   res=requests.get(url,timeout=(5,10))
   if res.status_code==429:raise RuntimeError('market data throttled')
   res.raise_for_status()
   return json.loads(res.content.decode(encoding))
  except (requests.RequestException,ValueError):
   if attempt==2:raise
   time.sleep(1+attempt*2)

def chart(rows,day):
 z=[r for r in rows if r['localDateTime'][:8]==day and '090000'<=r['localDateTime'][8:]<='153000']
 if not z or z[-1]['localDateTime'][8:]!='153000':return None
 return [int(z[0]['openPrice']),int(max(r['highPrice'] for r in z)),int(min(r['lowPrice'] for r in z)),int(z[-1]['currentPrice']),int(z[-1]['accumulatedTradingVolume'])]

def batch(codes):
 a=get('https://polling.finance.naver.com/api/realtime?query=SERVICE_ITEM:'+','.join(codes),'cp949')['result']
 at=datetime.fromtimestamp(a['time']/1000,KST)
 if at.date()!=now().date() or at.strftime('%H%M')<'1531':raise ValueError('session timestamp')
 return at.strftime('%H%M'),a['areas'][0]['datas']

def main():
 ts=now()
 if ts.weekday()>4:return
 start=ts.replace(hour=15,minute=31,second=5,microsecond=0)
 if ts<start:
  if ts.hour<14:return
  time.sleep((start-ts).total_seconds())
 ts=now();date=str(ts.date());day=date.replace('-','')
 target=Path('output/close_kr.json')
 if target.exists() and json.loads(target.read_text()).get('date')==date:return
 ix=get('https://m.stock.naver.com/api/index/KOSDAQ/price?pageSize=30&page=1')
 if ix[0]['localTradedAt'][:10]!=date:
  print('No closing index for',date);return
 prev=ix[1]['localTradedAt'][:10]
 with gzip.open('output/recent_kr.csv.gz','rt') as f:
  old={r['Code']:r for r in csv.DictReader(f) if r['Date']==prev}
 if len(old)<2500:raise ValueError('missing prior session')
 codes=sorted(old);refs={};rows={};later=[];closes={}
 with ThreadPoolExecutor(4) as ex:
  for stamp,items in ex.map(batch,[codes[i:i+75] for i in range(0,len(codes),75)]):
   for x in items:
    c=x['cd']
    if not x['aq'] or not x['sv'] or not x['countOfListedStock']:continue
    refs[c]=[x['countOfListedStock'],x['sv']]
    if stamp<'1540':
     rows[c]=[x[k] for k in ('ov','hv','lv','nv','aq','aa')]+refs[c]
    else:
     closes[c]=x.get('pcv')
     later.append(c)
 def load(c):
  time.sleep(.2)
  try:
   j=get('https://api.stock.naver.com/chart/domestic/item/'+c+'?periodType=week')
   if not isinstance(j,dict) or not isinstance(j.get('priceInfos'),dict) or j.get('stockExchangeType')!='KRX' or j.get('code')!=c or str(j.get('localDateTimeNow',''))[:12]<day+'1530':return c,None
   a=j['priceInfos']
   bar=chart(a.get(day,[]),day)
   if bar and (not closes[c] or closes[c]==bar[3]):return c,bar+[None]+refs[c]
   candles=[r for r in a.get(day,[]) if '090000'<=r['localDateTime'][8:]<'153000']
   if not bar and candles and (not closes[c] or closes[c]==candles[-1]['currentPrice']):
    r=candles[-1]
    return c,[int(candles[0]['openPrice']),int(max(t['highPrice'] for t in candles)),int(min(t['lowPrice'] for t in candles)),int(r['currentPrice']),int(r['accumulatedTradingVolume']),None]+refs[c]
  except (AttributeError,IndexError,TypeError,requests.RequestException,KeyError,ValueError):pass
  return c,None
 if later:
  print("rebuilding regular OHLCV from KRX bars",len(later),flush=True)
  with ThreadPoolExecutor(6) as pool:
   for c,r in pool.map(load,later):
    if r:rows[c]=r
 rows={c:x for c,x in rows.items() if 0<x[2]<=min(x[0],x[3])<=max(x[0],x[3])<=x[1] and x[4]>0}
 if len(rows)<2400 or len(rows)<len(refs)*.98:raise RuntimeError('insufficient coverage')
 out=dict(date=date,previous=prev,kosdaq_pct=float(ix[0]['fluctuationsRatio']),rows=rows,total=len(old),run_at=now().isoformat())
 target.write_text(json.dumps(out,separators=(',',':')))
 print(date,'closing bars',len(rows),flush=True)
if __name__=='__main__':main()
