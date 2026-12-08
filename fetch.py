import csv, io, json, urllib.request, pathlib, datetime
from zoneinfo import ZoneInfo
from monitor_v3 import write as atomic_write, dated
root=pathlib.Path('data'); root.mkdir(exist_ok=True)
urls={'options':'https://openapi.taifex.com.tw/v1/DailyMarketReportOpt','futures':'https://openapi.taifex.com.tw/v1/DailyMarketReportFut','institutions':'https://openapi.taifex.com.tw/v1/MarketDataOfMajorInstitutionalTradersDetailsOfCallsAndPutsBytheDate','index':'https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX'}
status={}; now=datetime.datetime.now(ZoneInfo('Asia/Taipei')).isoformat()
for key,url in urls.items():
 try:
  req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'})
  with urllib.request.urlopen(req,timeout=45) as r: raw=r.read().decode('utf-8-sig')
  try: rows=json.loads(raw)
  except json.JSONDecodeError: rows=list(csv.DictReader(io.StringIO(raw)))
  if not isinstance(rows,list) or not rows or not isinstance(rows[0],dict): raise ValueError('unexpected or empty response')
  if key=='options': rows=[r for r in rows if str(r.get('Contract',r.get('契約',''))).startswith('TXO') or str(r.get('Contract',r.get('契約',''))).startswith('TX')]
  if not rows: raise ValueError('no matching rows')
  groups={}
  for row in rows:
   day=dated(row.get('Date',row.get('日期')))
   groups.setdefault(day,[]).append(row)
  newest=max(groups)
  payload={'date':newest,'fetched':now,'source':url,'rows':rows}
  save_market=root/(key+'.json')
  if save_market.exists():
   old=json.loads(save_market.read_text(encoding='utf8'))
   old_date=max(dated(r.get('Date',r.get('日期'))) for r in old['rows'])
   if newest<old_date:
    raise ValueError('來源日期 '+newest+' 早於現有資料 '+old_date)
  for day, group in groups.items():
   atomic_write(root/'history'/day/(key+'.json'),dict(payload,date=day,rows=group))
  atomic_write(save_market,payload)
  status[key]={'ok':True,'count':len(rows),'date':newest}
 except Exception as e: status[key]={'ok':False,'error':str(e)}

import re, math

def fetch_text(url):
 req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json,text/html'})
 with urllib.request.urlopen(req,timeout=45) as r: return r.read().decode('utf-8-sig')

def walk(x,path=()):
 if isinstance(x,dict):
  yield path,x
  for k,v in x.items(): yield from walk(v,path+(str(k),))
 elif isinstance(x,list):
  for v in x: yield from walk(v,path)

def extract(doc):
 candidates=[]
 for path,r in walk(doc):
  if not all(k in r for k in ('trade_date','contract_code','contracts','expiry_date')): continue
  if any(k in r for k in ('action','contracts_before','contracts_after')): continue
  if '00406A' not in [str(v) for v in r.values() if isinstance(v,str)] and '00406A' not in path: continue
  d=str(r['trade_date']).replace('-',''); datetime.datetime.strptime(d,'%Y%m%d')
  q=float(r['contracts']); assert math.isfinite(q) and q.is_integer()
  name=str(r.get('contract_name','')); kind='Call' if '買權' in name else 'Put' if '賣權' in name else 'Future' if '期貨' in name else 'Unknown'
  candidates.append((d,kind,r,int(q)))
 if not candidates: raise ValueError('No verified fund contract rows')
 d=max(x[0] for x in candidates); rows=[]; seen=set()
 for day,kind,r,q in candidates:
  if day!=d: continue
  key=json.dumps(r,sort_keys=True,ensure_ascii=False)
  if key in seen: continue
  seen.add(key); rows.append({'kind':kind,'name':r.get('contract_name'),'code':r['contract_code'],'expiry':r['expiry_date'],'quantity':q,'strike':r.get('strike'),'weighted':r.get('strike_is_weighted')})
 if not any(r['kind'] in ('Call','Put') for r in rows): raise ValueError('No recognized option rows')
 return {'date':d,'rows':rows}

def save(name,payload):
 path=root/name
 if path.exists() and payload.get('date'):
  previous=json.loads(path.read_text(encoding='utf8')).get('date')
  if previous and dated(payload['date'])<dated(previous):
   raise ValueError('來源日期 '+payload['date']+' 早於現有資料 '+previous)
 atomic_write(path,payload)
# Public fund summary; do not infer contracts from strategy labels.
from html.parser import HTMLParser
class Visible(HTMLParser):
 def __init__(self): super().__init__(); self.parts=[]; self.skip=0
 def handle_starttag(self,tag,attrs):
  if tag in ('script','style'): self.skip+=1
 def handle_endtag(self,tag):
  if tag in ('script','style'): self.skip=max(0,self.skip-1)
 def handle_data(self,s):
  if not self.skip: self.parts.append(s)
def summary(raw):
 t=Visible(); t.feed(raw); text=' '.join(' '.join(t.parts).split())
 m=re.search(r'00406A.{0,100}?持股摘要\s*[（(]資料日\s*(\d{4}-\d{2}-\d{2})[）)]',text)
 if not m: raise ValueError('No dated fund summary')
 day=datetime.date.fromisoformat(m[1]).strftime('%Y%m%d'); section=text[m.end():m.end()+1800]
 count=re.search(r'目前持有\s*(\d+)\s*檔股票',section)
 if not count: raise ValueError('No stock count')
 head=re.search(r'前十大持股[（(]依市值權重[）)]',section)
 rows=[]
 if head:
  for r in re.finditer(r'([\u4e00-\u9fffA-Za-z0-9-]{1,25})\s*[（(](\d{4,6}[A-Z]?)[）)]\s*(\d+(?:\.\d+)?)\s*%',section[head.end():]):
   if len(rows)>=10 or any(x['code']==r[2] for x in rows): break
   weight=float(r[3]);
   if not 0<=weight<=100: break
   rows.append({'name':r[1],'code':r[2],'weight':weight})
 return {'date':day,'stock_count':int(count[1]),'covered_call':True if re.search(r'有賣出買權\s*[（(]Covered Call',section[:head.start() if head else 200]) else None,'rows':rows}
try:
 url='https://etf.ujusoft.com/fund/00406A'; z=summary(fetch_text(url)); z.update(source=url,fetched=now)
 target=root/'history'/z['date']; target.mkdir(parents=True,exist_ok=True)
 atomic_write(target/'00406A-summary.json',z)
 save('00406A-summary.json',z); status['fund_stocks']={'ok':True,'count':len(z['rows'])}
except Exception as exc: status['fund_stocks']={'ok':False,'error':str(exc)}
try:
 url='https://etf.ujusoft.com/api/derivatives'
 doc=json.loads(fetch_text(url))
 if doc.get('available') is not True: raise ValueError('API unavailable')
 day=datetime.date.fromisoformat(doc['latest']['00406A']).isoformat()
 z={'date':day.replace('-',''),'source':url,'fetched':now}
 for k in ('current_options','current_futures','series','events','settlements','estimate_checks'):
  a=doc.get(k)
  if not isinstance(a,list): raise ValueError('Missing '+k)
  z[k]=[r for r in a if isinstance(r,dict) and r.get('etf_code')=='00406A']
 for k in ('current_options','current_futures'):
  def normalize_date(value):
   s=str(value).replace('-','').replace('/','')
   return datetime.datetime.strptime(s,'%Y%m%d').date().isoformat()
  for r in z[k]: r['trade_date']=normalize_date(r.get('trade_date'))
  dates=sorted({r['trade_date'] for r in z[k]})
  print(k, 'source dates:', dates, 'reference:', day)
  z[k+'_other_dates']=[r for r in z[k] if r['trade_date']!=day]
  z[k]=[r for r in z[k] if r['trade_date']==day]
  for r in z[k]:
   if not math.isfinite(float(r['contracts'])) or not r.get('contract_code'): raise ValueError('Invalid contract')
 if not z['current_options'] and not z['current_futures']: raise ValueError('No positions matching reference date '+day+'; other dates: '+str({k:[r['trade_date'] for r in z[k+'_other_dates']] for k in ('current_options','current_futures')}))
 save('00406A-v16.json',z)
 folder=root/'history'/z['date']; folder.mkdir(parents=True,exist_ok=True)
 atomic_write(folder/'00406A-v16.json',z)
 status['00406A']={'ok':True,'count':len(z['current_options'])+len(z['current_futures'])}
except Exception as exc: status['00406A']={'ok':False,'error':str(exc)}
try:
 url='https://etf.ujusoft.com/api/derivative-history?etf=00406A'
 h=json.loads(fetch_text(url))
 if h.get('available') is not True or h.get('etf')!='00406A': raise ValueError('History fund mismatch')
 for k in ('legs','index','settlements','exposure'):
  if not isinstance(h.get(k),list): raise ValueError('Missing '+k)
 h.update(source=url,fetched=now); save('00406A-history16.json',h)
 status['fund_history']={'ok':True,'count':len(h['exposure'])}
except Exception as exc: status['fund_history']={'ok':False,'error':str(exc)}
try:
 from html.parser import HTMLParser
 class Text(HTMLParser):
  def __init__(self): super().__init__(); self.parts=[]
  def handle_data(self,s): self.parts.append(s)
 url='https://www.twse.com.tw/zh/ETFortune/etfInfo/00406A'; t=Text(); t.feed(fetch_text(url)); s=' '.join(' '.join(t.parts).split()); m=re.search(r'資產規模[（(]億元[）)]\s*([0-9,.]+)',s)
 if not m or '00406A' not in s: raise ValueError('Fund size not recognized')
 save('00406A-size.json',{'source':url,'fetched':now,'size':float(m[1].replace(',',''))}); status['fund_size']={'ok':True,'count':1}
except Exception as exc: status['fund_size']={'ok':False,'error':str(exc)}
atomic_write(root/'status.json',{'attempt':now,'sources':status})
print(status)
