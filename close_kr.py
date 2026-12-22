"""Capture verified KRX regular-session OHLCV, including delayed runs.
Historical traded value is estimated from KRX intraday bars, never from after-hours volume.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
import csv, gzip, io, json, time, urllib.request, urllib.error, argparse

KST=timezone(timedelta(hours=9))
ROOT=Path('output')
TARGET=ROOT/'close_kr.json'
ARCHIVE='https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/refs/heads/master/data/listing/krx/'
API='https://api.stock.naver.com/chart/domestic/item/'
POLL='https://polling.finance.naver.com/api/realtime?query=SERVICE_ITEM:'
def now():return datetime.now(KST)
def fetch(url):
 for i in range(3):
  try:
   req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
   with urllib.request.urlopen(req,timeout=18) as r:return r.read()
  except (OSError,ValueError):
   if i==2:raise
   time.sleep(2**i)
def get(url,encoding='utf8'):return json.loads(fetch(url).decode(encoding))
def read(p):return json.loads(p.read_text()) if p.exists() else {}
def session(ts,dates):
 limit=str(ts.date() if ts.strftime('%H%M')>='1531' else ts.date()-timedelta(days=1))
 return next((d for d in dates if d<=limit),None)
def chart(bars,day,reference):
 z=sorted((b for b in bars if b['localDateTime'][:8]==day and '090000'<=b['localDateTime'][8:]<='153000'),key=lambda b:b['localDateTime'])
 if not z or int(z[-1]['currentPrice'])!=reference:return
 v=0; amount=0
 for b in z:
  cum=int(b['accumulatedTradingVolume'])
  if cum<v:return
  amount+=(cum-v)*int(b['currentPrice']);v=cum
 if not v:return
 return [int(z[0]['openPrice']),int(max(r['highPrice'] for r in z)),int(min(r['lowPrice'] for r in z)),reference,v,amount]
def batch(codes,date,fast=True):
 a=get(POLL+','.join(codes),'cp949')['result']
 ts=datetime.fromtimestamp(a['time']/1000,KST)
 if str(ts.date())!=date or ts.strftime('%H%M')<'1531' or (fast and ts.strftime('%H%M')>='1540'):raise ValueError('outside capture window')
 return a['areas'][0]['datas']
def collect(date=None):
 ts=now()
 ix=get('https://m.stock.naver.com/api/index/KOSDAQ/price?pageSize=30&page=1')
 rates={x['localTradedAt'][:10]:float(x['fluctuationsRatio']) for x in ix}
 dates=sorted(rates,reverse=True)
 date=date or session(ts,dates)
 if date not in rates or date>session(ts,dates):raise ValueError('not a completed trading session')
 prev=next(d for d in dates if d<date)
 old=read(TARGET)
 if old.get('date','')>date:return old
 if old.get('date')==date and old.get('rows') and all(r[7]>0 for r in old['rows'].values()):return old
 day=date.replace('-','')
 roster={};references={}
 listing_date=date
 try:
  b=fetch(ARCHIVE+date+'.csv')
  for r in csv.DictReader(io.StringIO(b.decode('utf-8-sig'))):
   m=r['Market'].replace('KOSDAQ GLOBAL','KOSDAQ')
   if m not in ('KOSPI','KOSDAQ'):continue
   roster[r['Code']]=[r['Name'],m,int(r['Stocks']),int(float(r['Close'])) if r['Close'].replace('.','',1).isdigit() else 0,int(float(r['Volume'])) if r['Volume'].replace('.','',1).isdigit() else 0]
   if roster[r['Code']][3] and r.get('Changes','').lstrip('-').replace('.','',1).isdigit():references[r['Code']]=roster[r['Code']][3]-int(float(r['Changes']))
 except (OSError,ValueError,KeyError):
  roster={};listing_date=prev
 if len(roster)<2500:
  listing_date=prev;roster={}
  with gzip.open(ROOT/'recent_kr.csv.gz','rt') as f:
   for r in csv.DictReader(f):
    if r['Date']==prev:
     roster[r['Code']]=[r['Name'],r['Market'],int(float(r['MarketCap'])/float(r['Close'])) if float(r['Close']) else 0,0,0]
 if len(roster)<2500:raise ValueError('missing roster')
 codes=sorted(roster);rows={};refs={};source='NAVER_KRX_1530_BARS'
 ah=read(ROOT/'after_kr.json').get('sessions',{}).get(date,{}).get('rows',[])
 after_refs={x[0]:int(x[3]) for x in ah}
 if date==str(ts.date()) and '1531'<=ts.strftime('%H%M')<'1540':
  try:
   with ThreadPoolExecutor(6) as pool:
    groups=list(pool.map(lambda x:batch(x,date),[codes[i:i+75] for i in range(0,len(codes),75)]))
   for x in (x for g in groups for x in g):
    c=x['cd']
    if x['aq'] and x['sv'] and x['countOfListedStock'] and x['pcv']==x['nv']:
     rows[c]=[x[k] for k in ('ov','hv','lv','pcv','aq','aa')]+[x['countOfListedStock'],x['sv']]
   if len(rows)>=max(2400,len(codes)*.93):
    source='NAVER_KRX_CLOSE_CAPTURE'
  except (OSError,ValueError,KeyError):pass
 if source!='NAVER_KRX_CLOSE_CAPTURE':
  rows={}
  if date==str(ts.date()):
   # After the fast capture window, use the explicit regular close (pcv), not nv.
   with ThreadPoolExecutor(6) as pool:
    groups=list(pool.map(lambda x:batch(x,date,False),[codes[i:i+75] for i in range(0,len(codes),75)]))
   for x in (x for g in groups for x in g):
    if x.get('pcv') and x.get('aq') and x.get('countOfListedStock') and x['cd'] in roster:
     roster[x['cd']][2:]=[x['countOfListedStock'],x['pcv'],x['aq']]
     references[x['cd']]=x.get('sv',0)
   listing_date=date
  if listing_date!=date:raise RuntimeError('dated listing unavailable; retry after publication')
  for c,(name,m,shares,price,vol) in roster.items():
   if vol>0 and shares>0 and price>0:
    if c in after_refs and after_refs[c]!=price:continue
    ref=references.get(c,0)
    if ref>0:refs[c]=[shares,price,ref]
  def load(c):
   time.sleep(.10)
   try:
    j=get(API+c+'?periodType=week')
    if j.get('stockExchangeType')!='KRX' or j.get('code')!=c or str(j.get('localDateTimeNow',''))[:12]<day+'1530':return c,None
    bar=chart(j.get('priceInfos',{}).get(day,[]),day,refs[c][1])
    if bar:return c,bar+[refs[c][0],refs[c][2]]
   except (OSError,ValueError,TypeError,KeyError,AttributeError):pass
   return c,None
  with ThreadPoolExecutor(12) as pool:
   for c,r in pool.map(load,refs):
    if r:rows[c]=r
 rows={c:x for c,x in rows.items() if c in roster and 0<x[2]<=min(x[0],x[3])<=max(x[0],x[3])<=x[1] and x[4]>0 and x[6]>0 and x[7]>0 and (c not in after_refs or x[3]==after_refs[c])}
 expected=sum(x[4]>0 for x in roster.values()) if listing_date==date else len(codes)
 missing=sorted(set(refs)-set(rows)) if refs else sorted(set(codes)-set(rows))
 print('regular coverage',date,len(rows),expected,'missing',len(missing),flush=True)
 if len(rows)<2400 or len(rows)<expected*.98:raise RuntimeError('insufficient verified regular coverage')
 out=dict(date=date,previous=prev,kosdaq_pct=rates[date],rows=rows,total=len(roster),expected_active=expected,source=source,amount_estimated=source=='NAVER_KRX_1530_BARS',missing=missing,listing={c:roster[c][:2] for c in rows},run_at=now().isoformat())
 tmp=TARGET.with_suffix('.tmp');tmp.write_text(json.dumps(out,ensure_ascii=False,separators=(',',':')));tmp.replace(TARGET)
 return out
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--date');p.add_argument('--wait-close',action='store_true');a=p.parse_args()
 ts=now()
 if a.wait_close and ts.weekday()<5 and '1510'<=ts.strftime('%H%M')<'1531':time.sleep((ts.replace(hour=15,minute=31,second=5,microsecond=0)-ts).total_seconds())
 out=collect(a.date);print('verified close:',out['date'],len(out['rows']),flush=True)
