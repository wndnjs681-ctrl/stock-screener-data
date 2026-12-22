#!/usr/bin/env python3
"""KR/US stock screener data builder.
GitHub Actions collects market data; Artifact consumes only generated JSON.
"""
from __future__ import annotations
import argparse, json, math, os, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests
try:
 import FinanceDataReader as fdr
except ImportError:
 fdr=None

OUT=Path('output'); OUT.mkdir(exist_ok=True)
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36'

SCHEMA=[
 {'key':'close','label':'종가','type':'number','unit':'price','group':'기본','better':None,'decimals':2},
 {'key':'chg1d','label':'전일대비','type':'number','unit':'%','group':'기본','better':'high','decimals':2},
 {'key':'market_cap','label':'시가총액','type':'number','unit':'currency','group':'기본','better':'high','decimals':0},
 {'key':'amount','label':'거래대금','type':'number','unit':'currency','group':'기본','better':'high','decimals':0},
 {'key':'sector','label':'섹터','type':'text','unit':'','group':'기본','better':None,'decimals':0},
]

def add_num(k,l,u,g,b=None,d=2): SCHEMA.append({'key':k,'label':l,'type':'number','unit':u,'group':g,'better':b,'decimals':d})
def add_bool(k,l,g): SCHEMA.append({'key':k,'label':l,'type':'bool','unit':'','group':g,'better':'true','decimals':0})
for w in (20,60,120,252): add_num(f'hi_gap{w}',f'{w}일 고점대비','%','신고가','high',2); add_bool(f'is_hi{w}',f'{w}일 신고가','신고가')
add_num('lo_gap252','52주 저점대비','%','신고가','high',2); add_num('pos52w','52주 위치','%','신고가','high',1)
for w in (5,20,60,120): add_num(f'sma{w}',f'SMA {w}','price','이동평균',None,2); add_bool(f'above_ma{w}',f'{w}일선 위','이동평균')
add_bool('ma_bull','정배열','이동평균'); add_bool('ma_bear','역배열','이동평균'); add_num('ma_above_count','이평선 위 개수','개','이동평균','high',0)
add_num('dist_ma20','20일 이격도','%','이동평균',None,2); add_num('dist_ma60','60일 이격도','%','이동평균',None,2); add_num('ma20_slope','20일선 기울기(5일)','%','이동평균','high',2); add_bool('golden_5_20','골든크로스 5/20','이동평균')
add_num('vol_ratio20','거래량배수 20일','x','거래량','high',2); add_num('vol_ratio60','거래량배수 60일','x','거래량','high',2); add_num('vol_burst','Vol Burst','x','거래량','high',2); add_num('obv_pos','OBV 위치','%','거래량','high',1); add_bool('obv_high','OBV 신고가','거래량'); add_bool('obv_div','OBV 다이버전스','거래량')
for w in (5,20,60,120): add_num(f'ret{w}',f'{w}일 수익률','%','모멘텀','high',2)
add_num('rsi14','RSI(14)','점','모멘텀',None,1); add_num('green_streak','연속 양봉','일','모멘텀','high',0)
add_num('bb_upper','볼린저 상한(150,1.5)','price','변동성',None,2); add_num('bb_gap','볼린저 상한 대비','%','변동성','high',2); add_num('bb_pctb','%B','%','변동성',None,1); add_num('bb_width','밴드폭','%','변동성',None,2); add_num('atr20','ATR(20)','%','변동성',None,2)
for k,l in [('per','PER'),('pbr','PBR'),('roe','ROE'),('div_yield','배당수익률'),('forward_per','선행 PER'),('forward_eps','선행 EPS'),('eps_growth','EPS 증가율'),('sector_per_rel','업종 중앙값 대비 PER'),('sector_pbr_rel','업종 중앙값 대비 PBR'),('per_band_pos','52주 PER 밴드 위치')]: add_num(k,l,'%' if k in ('roe','div_yield','eps_growth','per_band_pos') else ('x' if 'per' in k or 'pbr' in k else 'currency'),'밸류에이션','low' if 'per' in k or 'pbr' in k else None,2)

def _finite(v):
 try:
  f=float(v); return f if math.isfinite(f) else None
 except: return None

def _safe_str(v):
 if v is None: return ''
 try:
  if pd.isna(v): return ''
 except: pass
 return str(v).strip()

def rsi(s,n=14):
 d=s.diff(); up=d.clip(lower=0).ewm(alpha=1/n,adjust=False,min_periods=n).mean(); dn=(-d.clip(upper=0)).ewm(alpha=1/n,adjust=False,min_periods=n).mean()
 out=100-100/(1+up/dn)
 out=out.mask((dn==0)&(up>0),100).mask((up==0)&(dn>0),0).mask((up==0)&(dn==0),50)
 return out

def calc(df:pd.DataFrame)->dict:
 d=df.copy().dropna(subset=['Close']); c=d.Close.astype(float); h=d.High.astype(float); l=d.Low.astype(float); o=d.Open.astype(float); v=d.Volume.fillna(0).astype(float)
 x={}; x['close']=c.iloc[-1]; x['chg1d']=(c.iloc[-1]/c.iloc[-2]-1)*100 if len(c)>1 and c.iloc[-2] else None; x['amount']=c.iloc[-1]*v.iloc[-1]
 for w in (20,60,120,252):
  prior=h.iloc[-w:-1] if len(h)>=2 else h.iloc[:0]; mx=prior.max() if len(prior) else np.nan
  x[f'hi_gap{w}']=(c.iloc[-1]/mx-1)*100 if pd.notna(mx) and mx else None; x[f'is_hi{w}']=bool(h.iloc[-1]>=mx) if pd.notna(mx) else False
 lo=l.tail(252).min(); hi=h.tail(252).max(); x['lo_gap252']=(c.iloc[-1]/lo-1)*100 if lo else None; x['pos52w']=(c.iloc[-1]-lo)/(hi-lo)*100 if hi>lo else 50
 mas={w:c.rolling(w).mean() for w in (5,20,60,120)}
 for w,s in mas.items(): x[f'sma{w}']=s.iloc[-1]; x[f'above_ma{w}']=bool(c.iloc[-1]>s.iloc[-1]) if pd.notna(s.iloc[-1]) else False
 vals=[mas[w].iloc[-1] for w in (5,20,60,120)]; x['ma_bull']=all(pd.notna(vals)) and vals[0]>vals[1]>vals[2]>vals[3]; x['ma_bear']=all(pd.notna(vals)) and vals[0]<vals[1]<vals[2]<vals[3]; x['ma_above_count']=sum(x[f'above_ma{w}'] for w in (5,20,60,120))
 x['dist_ma20']=(c.iloc[-1]/mas[20].iloc[-1]-1)*100 if pd.notna(mas[20].iloc[-1]) else None; x['dist_ma60']=(c.iloc[-1]/mas[60].iloc[-1]-1)*100 if pd.notna(mas[60].iloc[-1]) else None; x['ma20_slope']=(mas[20].iloc[-1]/mas[20].iloc[-6]-1)*100 if len(c)>=26 and mas[20].iloc[-6] else None
 x['golden_5_20']=bool(len(c)>=22 and mas[5].iloc[-1]>mas[20].iloc[-1] and mas[5].iloc[-2]<=mas[20].iloc[-2])
 for w in (20,60):
  base=v.iloc[-w:-1].mean(); x[f'vol_ratio{w}']=v.iloc[-1]/base if base else None
 x['vol_burst']=v.tail(5).mean()/v.tail(60).mean() if v.tail(60).mean() else None
 obv=(np.sign(c.diff()).fillna(0)*v).cumsum(); omin,omax=obv.tail(252).min(),obv.tail(252).max(); x['obv_pos']=(obv.iloc[-1]-omin)/(omax-omin)*100 if omax>omin else 50; x['obv_high']=bool(obv.iloc[-1]>=obv.iloc[-252:-1].max()) if len(obv)>1 else False
 x['obv_div']=bool(len(c)>=21 and c.iloc[-1]<c.iloc[-20] and obv.iloc[-1]>obv.iloc[-20])
 for w in (5,20,60,120): x[f'ret{w}']=(c.iloc[-1]/c.iloc[-1-w]-1)*100 if len(c)>w and c.iloc[-1-w] else None
 x['rsi14']=rsi(c).iloc[-1]; streak=0
 for i in range(len(d)-1,-1,-1):
  if c.iloc[i]>o.iloc[i]: streak+=1
  else: break
 x['green_streak']=streak
 mid=c.rolling(150).mean(); sd=c.rolling(150).std(ddof=0); upper=mid+1.5*sd; lower=mid-1.5*sd; x['bb_upper']=upper.iloc[-1]; x['bb_gap']=(c.iloc[-1]/upper.iloc[-1]-1)*100 if pd.notna(upper.iloc[-1]) else None; x['bb_pctb']=(c.iloc[-1]-lower.iloc[-1])/(upper.iloc[-1]-lower.iloc[-1])*100 if pd.notna(upper.iloc[-1]) and upper.iloc[-1]>lower.iloc[-1] else None; x['bb_width']=(upper.iloc[-1]-lower.iloc[-1])/mid.iloc[-1]*100 if pd.notna(mid.iloc[-1]) and mid.iloc[-1] else None
 pc=c.shift(); tr=pd.concat([(h-l),(h-pc).abs(),(l-pc).abs()],axis=1).max(axis=1); atr=tr.rolling(20).mean(); x['atr20']=atr.iloc[-1]/c.iloc[-1]*100 if pd.notna(atr.iloc[-1]) else None
 return {k:(_finite(val) if not isinstance(val,(bool,str)) else val) for k,val in x.items()}

def load_json(p):
 try: return json.loads(Path(p).read_text(encoding='utf-8'))
 except: return {}


KRX_BASE='https://data-dbg.krx.co.kr/svc/apis/sto'
KRX_ENDPOINTS={'KOSPI':'stk_bydd_trd','KOSDAQ':'ksq_bydd_trd'}
KRX_CACHE=Path('cache/kr_ohlcv.csv.gz')

def _numstr(v):
 s=_safe_str(v).replace(',','')
 try: return float(s) if s else np.nan
 except: return np.nan

def krx_get_day(day):
 key=os.environ.get('KRX_API_KEY','').strip()
 if not key: raise RuntimeError('KRX_API_KEY is missing')
 frames=[]; bas=pd.Timestamp(day).strftime('%Y%m%d')
 for market,api_id in KRX_ENDPOINTS.items():
  r=requests.get(f'{KRX_BASE}/{api_id}',headers={'AUTH_KEY':key},params={'basDd':bas},timeout=30)
  r.raise_for_status()
  if 'OutBlock_1' not in r.json(): raise RuntimeError('invalid KRX response')
  js=r.json(); rows=js.get('OutBlock_1') or []
  if not isinstance(rows,list): raise RuntimeError(f'KRX {market} {bas}: unexpected response')
  if rows:
   z=pd.DataFrame(rows); z['Market']=market; frames.append(z)
 return pd.concat(frames,ignore_index=True) if frames else pd.DataFrame()

def normalize_krx(z):
 if z.empty: return pd.DataFrame(columns=['Date','Code','Name','Market','Open','High','Low','Close','Volume','Amount','MarketCap'])
 out=pd.DataFrame({
  'Date':pd.to_datetime(z['BAS_DD'],format='%Y%m%d',errors='coerce'),
  'Code':z['ISU_CD'].map(_safe_str),'Name':z['ISU_NM'].map(_safe_str),'Market':z['Market'].map(_safe_str),
  'Open':z['TDD_OPNPRC'].map(_numstr),'High':z['TDD_HGPRC'].map(_numstr),'Low':z['TDD_LWPRC'].map(_numstr),
  'Close':z['TDD_CLSPRC'].map(_numstr),'Volume':z['ACC_TRDVOL'].map(_numstr),
  'Amount':z['ACC_TRDVAL'].map(_numstr),'MarketCap':z['MKTCAP'].map(_numstr)})
 for c in ['Open','High','Low','Close','Volume','Amount','MarketCap']:
  out[c]=pd.to_numeric(out[c],errors='coerce')
 return out.dropna(subset=['Date','Code','Close'])

def _save_krx_cache(cache, new_frames=None):
 frames=[cache] if isinstance(cache,pd.DataFrame) and len(cache) else []
 if new_frames: frames.extend([x for x in new_frames if isinstance(x,pd.DataFrame) and len(x)])
 if not frames: return pd.DataFrame()
 out=pd.concat(frames,ignore_index=True)
 out['Date']=pd.to_datetime(out['Date'],errors='coerce')
 out['Code']=out['Code'].astype(str).str.replace(r'\.0$','',regex=True).str.zfill(6)
 for c in ['Open','High','Low','Close','Volume','Amount','MarketCap']:
  if c in out: out[c]=pd.to_numeric(out[c],errors='coerce')
 out=out.dropna(subset=['Date','Code','Close']).drop_duplicates(['Date','Code'],keep='last').sort_values(['Date','Code'])
 KRX_CACHE.parent.mkdir(parents=True,exist_ok=True)
 tmp=KRX_CACHE.with_suffix('.tmp.gz')
 out.to_csv(tmp,index=False,compression='gzip')
 tmp.replace(KRX_CACHE)
 return out

KST=timezone(timedelta(hours=9))
FDR_LIST='https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/refs/heads/master/data/listing/krx/'
KR_META={}

def retry(fn,label,attempts=3):
 for n in range(attempts):
  try: return fn()
  except Exception as exc:
   print(f'{label} attempt {n+1}: {type(exc).__name__}',flush=True)
   if n+1>=attempts: raise
   time.sleep(2**(n+1))

def public(url):
 r=requests.get(url,timeout=(8,25))
 r.raise_for_status()
 return r

def sessions(end):
 rows=public('https://m.stock.naver.com/api/index/KOSDAQ/price?pageSize=30&page=1').json()
 rates={pd.Timestamp(x['localTradedAt'][:10]):float(x['fluctuationsRatio']) for x in rows if x.get('closePrice')}
 rates={d:r for d,r in rates.items() if d<=end and math.isfinite(r)}
 if len(rates)<5 or (end-max(rates)).days>7: raise ValueError('stale KOSDAQ calendar')
 return rates

def checked(z,day):
 if z.empty or not z.Date.eq(day).all() or z.Code.duplicated().any(): raise ValueError('wrong or missing day')
 counts=z.Market.value_counts()
 if counts.get('KOSPI',0)<850 or counts.get('KOSDAQ',0)<1650: raise ValueError('partial market')
 active=z.loc[z.Volume>0]
 if len(active)<2300 or not ((active.High>=active.Close)&(active.Low<=active.Close)&(active.Low>0)&(active.MarketCap>0)).all(): raise ValueError('invalid OHLCV')
 return z

def archive(day):
 import io
 z=pd.read_csv(io.BytesIO(public(FDR_LIST+str(day.date())+'.csv').content),dtype={'Code':str})
 z['Market']=z.Market.replace({'KOSDAQ GLOBAL':'KOSDAQ'})
 z=z.loc[z.Market.isin(KRX_ENDPOINTS)].copy()
 z['Date']=day
 return z.rename(columns={'Marcap':'MarketCap'})[['Date','Code','Name','Market','Open','High','Low','Close','Volume','Amount','MarketCap']]

def closing_batch(codes,day):
 r=public('https://polling.finance.naver.com/api/realtime?query=SERVICE_ITEM:'+','.join(codes))
 data=json.loads(r.content.decode('cp949'))['result']
 at=datetime.fromtimestamp(data['time']/1000,KST)
 if at.date()!=day.date() or not (15,31)<=(at.hour,at.minute)<(15,40): raise ValueError('outside regular close capture window')
 batch={x['cd']:x for x in data['areas'][0]['datas']}
 if set(batch)!=set(codes): raise ValueError('partial quote batch')
 return batch

def backup(day,today,rates):
 snapshot=load_json(OUT/'close_kr.json')
 if snapshot.get('date','')<str(day.date()) and rates and day==max(rates):
  from close_kr import collect
  snapshot=collect(str(day.date()))
 if snapshot.get('date')==str(day.date()):
  hist=pd.read_csv(OUT/'recent_kr.csv.gz',dtype={'Code':str})
  old=hist.loc[hist.Date==snapshot['previous']].set_index('Code')
  records=[]
  for code,(o,h,l,c,v,amount,shares,ref) in snapshot['rows'].items():
   meta=snapshot.get('listing',{}).get(code)
   if not meta and code in old.index:meta=[old.at[code,'Name'],old.at[code,'Market']]
   if meta:records.append([day,code,*meta,o,h,l,c,v,amount if amount is not None else c*v,c*shares])
  return checked(pd.DataFrame(records,columns=['Date','Code','Name','Market','Open','High','Low','Close','Volume','Amount','MarketCap']),day),snapshot.get('source','NAVER_KRX_CLOSE')
 z=retry(lambda:archive(day),'KRX listing')
 # The dated listing can be intraday. Replace every price field for today's market.
 if day==today:
  codes=z.Code.tolist(); quotes={}
  for i in range(0,len(codes),75):
   quotes.update(retry(lambda:closing_batch(codes[i:i+75],day),'KRX close'))
   time.sleep(.25)
  for col,key in zip(['Open','High','Low','Close','Volume','Amount'],['ov','hv','lv','nv','aq','aa']):
   z[col]=[quotes[c][key] for c in codes]
  z['MarketCap']=[quotes[c]['countOfListedStock']*quotes[c]['nv'] for c in codes]
  return checked(z,day),'NAVER_KRX_CLOSE'
 # Confirm historical files against the next session's reference closes.
 import io
 later=sorted(d for d in rates if d>day)
 if not later: raise RuntimeError('no next session to confirm historical close')
 nxt=pd.read_csv(io.BytesIO(public(FDR_LIST+str(later[0].date())+'.csv').content),dtype={'Code':str})
 ref=nxt.set_index('Code')
 common=z.set_index('Code').Close.to_frame('prior').join((ref.Close-ref.Changes).rename('reference')).dropna()
 if len(common)<2400 or (common.prior==common.reference).mean()<.985: raise RuntimeError('unconfirmed historical close')
 return checked(z,day),'FDR_KRX'

def update_krx_cache(bootstrap_days=430, checkpoint_every=10):
 now=datetime.now(KST)
 today=pd.Timestamp(now.date())
 end=today if (now.hour,now.minute)>=(15,35) else today-pd.Timedelta(days=1)
 cache=pd.read_csv(KRX_CACHE,dtype={'Code':str},parse_dates=['Date']) if KRX_CACHE.exists() else pd.DataFrame()
 existing=set(cache.Date) if len(cache) else set()
 if existing and max(existing)>end: raise RuntimeError('future KRX date')
 try: rates=retry(lambda:sessions(end),'KOSDAQ index')
 except Exception:
  rates={}
  print('::warning::Index unavailable. Requiring KRX weekday data.')
 previous=load_json(OUT/'universe_kr.json') or {}
 provisional={pd.Timestamp(d):v for d,v in previous.get('provisional',{}).items()}
 start=max(existing)+pd.Timedelta(days=1) if existing else end-pd.Timedelta(days=bootstrap_days)
 days=set(pd.date_range(start,end,freq='B'))|set(provisional)
 # KRX daily totals can include post-close trades. Rebuild the latest session
 # with the explicitly verified 15:30 snapshot even if a daily file already exists.
 if rates and (max(rates) not in existing or not str(provisional.get(max(rates),'')).startswith('NAVER_KRX_')):days.add(max(rates))
 if rates:
  days={d for d in days if d<min(rates) or d in rates}|(set(rates)-existing)
  if max(rates)<end and end.weekday()<5:
   # Weekday holiday or delayed benchmark. Check KRX independently.
   days.add(end)
 pending=[]; replaced=set()
 for day in sorted(days):
  if day in existing and str(provisional.get(day,'')).startswith('NAVER_KRX_'):
   print('Keeping verified regular-session bars',day.date(),flush=True);continue
  if rates and day==max(rates):
   z,src=backup(day,today,rates)
   if not src.startswith('NAVER_KRX_'):raise RuntimeError('latest regular session is not verified')
   provisional[day]=src;pending.append(z);replaced.add(day)
   print(day.date(),src,len(z),flush=True);continue
  def official():
   z=normalize_krx(krx_get_day(day))
   if z.empty and rates and day not in rates and day not in existing: return z
   return checked(z,day)
  try:
   z=retry(official,'KRX '+str(day.date()),2 if day in provisional else 3)
   if z.empty:
    if day==end and end.weekday()<5:
     print('::warning::No trading session confirmed for',day.date())
    continue
   src='KRX'; provisional.pop(day,None)
  except Exception:
   if day in existing and day in provisional:
    print('::warning::Retaining provisional day',day.date()); continue
   z,src=backup(day,today,rates)
   provisional[day]=src
   print('::warning::KRX unavailable, using',src,day.date())
  pending.append(z); replaced.add(day)
  print(day.date(),src,len(z),flush=True)
 if pending:
  if len(cache): cache=cache.loc[~cache.Date.isin(replaced)]
  cache=pd.concat([cache,*pending],ignore_index=True)
 if cache.empty: raise RuntimeError('no prices')
 latest=cache.Date.max()
 if rates and (set(rates)-set(cache.Date)): raise RuntimeError('missing recent trading session')
 if previous.get('date','')>str(latest.date()): raise RuntimeError('refusing date regression')
 if (end-latest).days>7: raise RuntimeError('stale close')
 checked(cache.loc[cache.Date==latest],latest)
 if pending: cache=_save_krx_cache(cache)
 KR_META.clear()
 KR_META.update(kosdaq_pct=rates.get(latest,previous.get('kosdaq_pct') if previous.get('date')==str(latest.date()) else None),source=provisional.get(latest,'KRX'),amount_estimated=provisional.get(latest)=='NAVER_KRX_1530_BARS',
                provisional={str(k.date()):v for k,v in provisional.items()})
 return cache

def build_kr():
 cache=update_krx_cache()
 sector_map=load_json(OUT/'sector_map_kr.json'); consensus=load_json(OUT/'consensus_kr.json')
 latest=cache.Date.max(); cur=cache.loc[cache.Date==latest].copy()
 bad=cur.Name.astype(str).str.contains(r'스팩|리츠|REIT',case=False,regex=True)|cur.Name.astype(str).str.endswith(('우','우B','우C'))
 cur=cur.loc[~bad]; rows=[]; series={}; dates=[]
 histories=cache.groupby('Code',sort=False)
 for _,rec in cur.iterrows():
  sym=str(rec.Code).zfill(6); hist=histories.get_group(sym).sort_values('Date').tail(320)
  if len(hist)<25: continue
  d=hist.set_index('Date')[['Open','High','Low','Close','Volume']].copy()
  d=d.apply(pd.to_numeric,errors='coerce').dropna(subset=['Open','High','Low','Close','Volume'])
  if len(d)<25: continue
  m=calc(d)
  m['amount']=_finite(rec.Amount); m['market_cap']=_finite(rec.MarketCap)
  if (m.get('amount') or 0)<100_000_000: continue
  meta=sector_map.get(sym,{}) if isinstance(sector_map,dict) else {}; con=consensus.get(sym,{}) if isinstance(consensus,dict) else {}
  m.update({'symbol':sym,'name':_safe_str(rec.Name) or sym,'sector':_safe_str(meta.get('sector') if isinstance(meta,dict) else meta) or '미분류'})
  eps=_finite(con.get('eps')); bps=_finite(con.get('bps')); feps=_finite(con.get('forward_eps') or con.get('cns_eps')); div=_finite(con.get('dvr'))
  m['per']=m['close']/eps if eps and eps>0 else None; m['pbr']=m['close']/bps if bps and bps>0 else None
  m['roe']=eps/bps*100 if eps is not None and bps else None; m['div_yield']=div; m['forward_eps']=feps
  m['forward_per']=m['close']/feps if feps and feps>0 else None; m['eps_growth']=(feps/eps-1)*100 if eps and feps else None
  m['sector_per_rel']=None; m['sector_pbr_rel']=None
  if eps and eps>0:
   ps=d.Close.astype(float).tail(252)/eps; mn,mx=ps.min(),ps.max()
   m['per_band_pos']=(m['per']-mn)/(mx-mn)*100 if mx>mn else 50
  else: m['per_band_pos']=None
  rows.append(m); series[sym]=pack_series(d); dates.append(d.index[-1])
 rdf=pd.DataFrame(rows)
 if len(rdf):
  for fld,outkey in [('per','sector_per_rel'),('pbr','sector_pbr_rel')]:
   med=rdf.assign(_v=pd.to_numeric(rdf[fld],errors='coerce')).groupby('sector')['_v'].median().to_dict()
   for r in rows:
    mm=_finite(med.get(r['sector'])); vv=_finite(r.get(fld)); r[outkey]=vv/mm if vv is not None and mm else None
 date=max(dates).strftime('%Y-%m-%d') if dates else latest.strftime('%Y-%m-%d')
 payload={**KR_META,'recent_file':'recent_kr.csv.gz','region':'kr','date':date,'run_at':datetime.now(timezone.utc).isoformat(),'schema':SCHEMA,'rows':rows}
 (OUT/'universe_kr.json').write_text(json.dumps(payload,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
 (OUT/'series_kr.json').write_text(json.dumps({'region':'kr','date':date,'dates':series_calendar(cache.set_index('Date')),'series':series},ensure_ascii=False,separators=(',',':')),encoding='utf-8')
 recent=cache.loc[cache.Date.isin(sorted(cache.Date.unique())[-30:])]
 recent.to_csv(OUT/'recent_kr.csv.gz',index=False,compression={'method':'gzip','mtime':0})
 print('wrote kr',len(rows),'date',date)

def yahoo_quotes(symbols):
 s=requests.Session(); s.headers['User-Agent']=UA
 try:
  s.get('https://fc.yahoo.com',timeout=20); crumb=s.get('https://query2.finance.yahoo.com/v1/test/getcrumb',timeout=20).text.strip()
 except Exception as e: print('Yahoo crumb failed:',e); return {}
 out={}
 for i in range(0,len(symbols),50):
  batch=symbols[i:i+50]
  try:
   r=s.get('https://query2.finance.yahoo.com/v7/finance/quote',params={'symbols':','.join(batch),'crumb':crumb},timeout=30); r.raise_for_status()
   for q in r.json().get('quoteResponse',{}).get('result',[]): out[_safe_str(q.get('symbol'))]=q
  except Exception as e: print('Yahoo batch failed:',i,e)
 return out

def listing(market):
 if fdr is None: raise RuntimeError('FinanceDataReader is required for data collection')
 return fdr.StockListing(market)

def kr_symbols():
 frames=[]
 for m in ('KOSPI','KOSDAQ'):
  try: frames.append(listing(m))
  except Exception as e: print('listing',m,e)
 if not frames: return pd.DataFrame()
 d=pd.concat(frames,ignore_index=True).drop_duplicates('Code')
 name=d.get('Name',pd.Series('',index=d.index)).astype(str)
 bad=name.str.contains(r'스팩|리츠|REIT',case=False,regex=True) | name.str.endswith(('우','우B','우C'))
 return d.loc[~bad].copy()

def us_symbols():
 frames=[]
 for m in ('S&P500','NASDAQ'):
  try: frames.append(listing(m))
  except Exception as e: print('listing',m,e)
 if not frames: return pd.DataFrame()
 d=pd.concat(frames,ignore_index=True)
 col='Symbol' if 'Symbol' in d else 'Code'; d=d.drop_duplicates(col).rename(columns={col:'Symbol'})
 return d

def fetch_history(sym,start):
 if fdr is None: raise RuntimeError('FinanceDataReader is required for data collection')
 for tries in range(3):
  try:
   d=fdr.DataReader(sym,start); 
   if len(d)>=25: return d
  except Exception as e:
   if tries==2: print('history failed',sym,e)
   time.sleep(1+tries)
 return None

def pack_series(df):
 d=df.tail(250).copy()
 for c in ('Open','High','Low','Close','Volume'):
  d[c]=pd.to_numeric(d[c],errors='coerce')
 d[['Open','High','Low','Close']]=d[['Open','High','Low','Close']].replace([np.inf,-np.inf],np.nan)
 d['Close']=d['Close'].ffill().bfill()
 for c in ('Open','High','Low'):
  d[c]=d[c].fillna(d['Close'])
 d['Volume']=d['Volume'].replace([np.inf,-np.inf],np.nan).fillna(0)
 if d['Close'].isna().any(): raise ValueError('series has no finite Close values')
 close=np.rint(d.Close).astype('int64').tolist(); vol=np.rint(d.Volume/1000).astype('int64').tolist()
 tail=d.tail(150); tc=np.rint(tail.Close).astype('int64'); delta=lambda x: (np.rint(x).astype('int64')-tc).tolist()
 return {'c':close,'v':vol,'n':len(d)-len(tail),'o':delta(tail.Open),'h':delta(tail.High),'l':delta(tail.Low)}

def series_calendar(df):
 return [pd.Timestamp(x).strftime('%Y-%m-%d') for x in sorted(pd.Index(df.index).unique())[-250:]]

def build_us():
 region='us'
 start=(pd.Timestamp.today()-pd.Timedelta(days=430)).strftime('%Y-%m-%d'); rows=[]; series={}; dates=[]; calendar_dates=set()
 sector_map=load_json(OUT/'sector_map_kr.json') if region=='kr' else {}; consensus=load_json(OUT/'consensus_kr.json') if region=='kr' else {}
 universe=kr_symbols() if region=='kr' else us_symbols(); symcol='Code' if region=='kr' else 'Symbol'; symbols=[_safe_str(x) for x in universe[symcol].tolist() if _safe_str(x)]
 yq=yahoo_quotes(symbols) if region=='us' else {}
 for idx,sym in enumerate(symbols):
  d=fetch_history(sym,start)
  if d is None: continue
  d=d.copy()
  for c in ('Open','High','Low','Close','Volume'):
   if c in d: d[c]=pd.to_numeric(d[c],errors='coerce')
  d=d.replace([np.inf,-np.inf],np.nan).dropna(subset=['Close'])
  if len(d)<25: continue
  dates.append(pd.Timestamp(d.index[-1])); m=calc(d)
  if (m.get('amount') or 0) < (100_000_000 if region=='kr' else 1_000_000): continue
  rec=universe.loc[universe[symcol].astype(str)==sym].iloc[0].to_dict(); name=_safe_str(rec.get('Name') or rec.get('Security') or sym); m.update({'symbol':sym,'name':name})
  if region=='kr':
   meta=sector_map.get(sym,{}) if isinstance(sector_map,dict) else {}; con=consensus.get(sym,{}) if isinstance(consensus,dict) else {}; m['sector']=_safe_str(meta.get('sector') if isinstance(meta,dict) else meta) or '미분류'
   eps=_finite(con.get('eps')); bps=_finite(con.get('bps')); feps=_finite(con.get('forward_eps') or con.get('cns_eps')); div=_finite(con.get('dvr')); m['per']=m['close']/eps if eps and eps>0 else None; m['pbr']=m['close']/bps if bps and bps>0 else None; m['roe']=eps/bps*100 if eps is not None and bps else None; m['div_yield']=div; m['forward_eps']=feps; m['forward_per']=m['close']/feps if feps and feps>0 else None; m['eps_growth']=(feps/eps-1)*100 if eps and feps else None
   mc=_finite(rec.get('Marcap') or rec.get('MarketCap')); m['market_cap']=mc
  else:
   q=yq.get(sym,{}); m['sector']=_safe_str(rec.get('Sector')) or _safe_str(rec.get('Industry')) or 'Unclassified'; m['market_cap']=_finite(q.get('marketCap') or rec.get('MarketCap')); m['per']=_finite(q.get('trailingPE')); m['forward_per']=_finite(q.get('forwardPE')); m['pbr']=_finite(q.get('priceToBook')); eps=_finite(q.get('epsTrailingTwelveMonths')); feps=_finite(q.get('epsForward')); bps=_finite(q.get('bookValue')); m['forward_eps']=feps; m['roe']=eps/bps*100 if eps is not None and bps else None; dy=_finite(q.get('dividendYield')); m['div_yield']=dy*100 if dy is not None and dy<=1 else dy; m['eps_growth']=(feps/eps-1)*100 if eps and feps else None
  m['sector_per_rel']=None; m['sector_pbr_rel']=None
  # 52-week PER band position: with a stable trailing EPS, PER band position equals price position over the same window.
  trail_eps = eps if 'eps' in locals() else None
  if trail_eps and trail_eps > 0:
   per_s = d.Close.astype(float).tail(252) / trail_eps
   pmin,pmax = per_s.min(),per_s.max(); m['per_band_pos']=(m['per']-pmin)/(pmax-pmin)*100 if m.get('per') is not None and pmax>pmin else 50
  else: m['per_band_pos']=None
  rows.append(m); series[sym]=pack_series(d); calendar_dates.update(pd.Timestamp(x).strftime('%Y-%m-%d') for x in d.tail(250).index)
  if idx%100==0: print(region,idx,'/',len(symbols),'kept',len(rows))
 # sector relative valuation
 rdf=pd.DataFrame(rows)
 if len(rdf):
  for field,outkey in [('per','sector_per_rel'),('pbr','sector_pbr_rel')]:
   med=rdf.assign(_v=pd.to_numeric(rdf[field],errors='coerce')).groupby('sector')['_v'].median().to_dict()
   for r in rows:
    mm=_finite(med.get(r['sector'])); vv=_finite(r.get(field)); r[outkey]=vv/mm if vv is not None and mm else None
 date=max(dates).strftime('%Y-%m-%d') if dates else None; payload={'region':region,'date':date,'run_at':datetime.now(timezone.utc).isoformat(),'schema':SCHEMA,'rows':rows}
 (OUT/f'universe_{region}.json').write_text(json.dumps(payload,ensure_ascii=False,separators=(',',':')),encoding='utf-8'); (OUT/f'series_{region}.json').write_text(json.dumps({'region':region,'date':date,'dates':sorted(calendar_dates)[-250:],'series':series},ensure_ascii=False,separators=(',',':')),encoding='utf-8')
 print('wrote',region,len(rows),'date',date)

def self_test():
 idx=pd.date_range('2025-01-01',periods=300,freq='B'); c=pd.Series(np.linspace(100,200,300),index=idx); d=pd.DataFrame({'Open':c-1,'High':c+1,'Low':c-2,'Close':c,'Volume':1000},index=idx); d.iloc[-1,d.columns.get_loc('High')]=999
 x=calc(d); assert x['is_hi20'] is True; assert x['sma5'] > x['sma20'] > x['sma60'] > x['sma120']; assert round(rsi(pd.Series(range(1,40))).iloc[-1])==100
 down=pd.Series(range(40,1,-1)); assert round(rsi(down).iloc[-1])==0
 assert _safe_str(np.nan)=='' and _safe_str(None)=='' and _safe_str(1.2)=='1.2'; assert len(pack_series(d)['c'])==250 and 'd' not in pack_series(d)
 bad=d.copy(); bad.iloc[-1,bad.columns.get_loc('Open')]=np.nan; bad.iloc[-2,bad.columns.get_loc('High')]=np.inf; bad.iloc[-3,bad.columns.get_loc('Volume')]=np.nan; assert len(pack_series(bad)['c'])==250
 print('self_test: OK')

if __name__=='__main__':
 ap=argparse.ArgumentParser(); ap.add_argument('--region',choices=['kr','us','all'],default='all'); ap.add_argument('--self-test',action='store_true'); a=ap.parse_args(); self_test()
 if not a.self_test:
  if a.region in ('kr','all'): build_kr()
  if a.region in ('us','all'): build_us()


