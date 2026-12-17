"""KRX auction close vs last trades strictly before the 18:00 and 20:00 cutoffs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
from pathlib import Path
import csv,gzip,json,time,requests,re
KST=timezone(timedelta(hours=9))
ROOT=Path('output')
DEST=ROOT/'after_kr.json'
def read(path):
 return json.loads(path.read_text()) if path.exists() else {}
def get(url):
 for i in range(3):
  try:
   r=requests.get(url,timeout=(5,12))
   if r.status_code==429:raise RuntimeError('provider throttle')
   r.raise_for_status()
   return r.json()
  except (ValueError,requests.RequestException):
   if i==2:raise
   time.sleep(2+i)
def extract(bars,date,cut,reference=None):
 day=date.replace('-','')
 ordered=sorted((b for b in bars if b['localDateTime'][:8]==day),key=lambda b:b['localDateTime'])
 base=None;last=None;v18=v20=p18=p20=t18=t20=None
 for b in ordered:
  t=b['localDateTime'][8:12]
  if t<'0900' or t>=cut:continue
  price=int(b['currentPrice']);vol=int(b['accumulatedTradingVolume'])
  if price<=0 or vol<0:continue
  if t<='1530':base=price
  if t<'1600':last=vol;continue
  if last is None or vol<last+(v20 or v18 or 0):return
  if vol==last:continue
  if t<'1800':p18,v18,t18=price,vol-last,t
  if cut=='2000':p20,v20,t20=price,vol-last,t
 if not base or (reference and base!=reference):return
 return [base,p18,v18,t18,p20,v20,t20]
def main():
 now=datetime.now(KST)
 days=get('https://m.stock.naver.com/api/index/KOSDAQ/price?pageSize=30&page=1')
 dates=[d['localTradedAt'][:10] for d in days if d['localTradedAt'][:10]<str(now.date()) or now.strftime('%H%M')>='1802'][:2]
 old=read(DEST).get('sessions',{})
 wanted={}
 for date in dates:
  cutoff='2000' if date<str(now.date()) or now.strftime('%H%M')>='2002' else '1800'
  prev=old.get(date,{})
  if prev.get('cut','')<cutoff or (prev.get('covered',0)<prev.get('total',0)*.97 and not prev.get('retried')):wanted[date]=cutoff
 if not wanted:return
 print('KRX pending cutoffs',wanted,flush=True)
 names={};refs={};active={}
 with gzip.open(ROOT/'recent_kr.csv.gz','rt') as src:
  for row in csv.DictReader(src):
   c=row['Code'];d=row['Date']
   if not re.fullmatch('[A-Z0-9]{6}',c):continue
   names[c]=[row['Name'],row['Market']]
   if d in wanted and float(row['Volume'] or 0)>0:
    active.setdefault(d,set()).add(c)
    refs[d,c]=int(float(row['Close']))
 regular=read(ROOT/'close_kr.json')
 if regular.get('date') in wanted:
  date=regular['date']
  for c,row in regular['rows'].items():
   active.setdefault(date,set()).add(c);refs[date,c]=row[3]
 codes=sorted(set.union(*(active.get(d,set(names)) for d in wanted)) & set(names))
 def task(c):
  time.sleep(.30)
  try:
   j=get('https://api.stock.naver.com/chart/domestic/item/'+c+'?periodType=week')
   if not isinstance(j,dict) or not isinstance(j.get('priceInfos'),dict) or j.get('stockExchangeType')!='KRX' or j.get('code')!=c:return c,{}
   out={}
   for date,cut in wanted.items():
    if date in active and c not in active[date]:continue
    k=date.replace('-','')
    if str(j.get('localDateTimeNow',''))[:12]<k+cut:continue
    result=extract(j['priceInfos'].get(k,[]),date,cut,refs.get((date,c)))
    if result:out[date]=result
   return c,out
  except (AttributeError,IndexError,KeyError,TypeError,ValueError,requests.RequestException):return c,{}
 collected={d:[] for d in wanted}
 with ThreadPoolExecutor(6) as pool:
  for c,result in pool.map(task,codes):
   for date,row in result.items():collected[date].append([c,*names[c],*row])
 for date,rows in collected.items():
  total=len(active.get(date,names)); prev=old.get(date,{})
  print(date,wanted[date],len(rows),total,flush=True)
  trades=sum(1 for r in rows if r[4] or r[7])
  print('verified trades',trades,'missing',sorted(active.get(date,set(names))-{r[0] for r in rows})[:20],flush=True)
  if not trades or len(rows)<total*.95 or len(rows)<2000:
   if date==dates[0]:print('::warning::partial session; keep last verified cut',flush=True)
   continue
  if prev.get('cut')==wanted[date] and len(rows)<prev.get('covered',0):continue
  old[date]=dict(cut=wanted[date],covered=len(rows),total=total,retried=prev.get('cut')==wanted[date],rows=[r for r in rows if r[4] or r[7]])
 if not old or dates[0] in wanted and old.get(dates[0],{}).get("cut","")<wanted[dates[0]]:raise ValueError("partial latest session")
 DEST.write_text(json.dumps(dict(updated=datetime.now(KST).isoformat(),sessions={d:old[d] for d in sorted(old,reverse=True)[:3]}),ensure_ascii=False,separators=(',',':')))
if __name__=='__main__':main()
