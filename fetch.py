import csv, io, json, urllib.request, pathlib, datetime
from zoneinfo import ZoneInfo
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
  payload={'fetched':now,'source':url,'rows':rows}; (root/(key+'.json')).write_text(json.dumps(payload,ensure_ascii=False),encoding='utf8')
  groups={}
  for row in rows:
   day=str(row.get('Date',row.get('日期',''))).replace('/','').replace('-','')
   if day.isdigit() and len(day)==7: day=str(int(day[:3])+1911)+day[3:]
   if day.isdigit() and len(day)==8: groups.setdefault(day,[]).append(row)
  for day, group in groups.items():
   folder=root/'history'/day; folder.mkdir(parents=True,exist_ok=True)
   (folder/(key+'.json')).write_text(json.dumps(dict(payload,rows=group),ensure_ascii=False),encoding='utf8')
  status[key]={'ok':True,'count':len(rows)}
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
 (root/name).write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False),encoding='utf8')
try:
 url='https://etf.ujusoft.com/api/health'; z=extract(json.loads(fetch_text(url))); z.update(source=url,fetched=now)
 target=root/'history'/z['date']; target.mkdir(parents=True,exist_ok=True)
 (target/'00406A-v13.json').write_text(json.dumps(z,ensure_ascii=False,allow_nan=False),encoding='utf8')
 save('00406A-v13.json',z)
 history=[]
 for f in sorted((root/'history').glob('*/00406A-v13.json')):
  h=json.loads(f.read_text()); history.append({'date':h['date'],'rows':h['rows']})
 save('00406A-v13-history.json',history); status['00406A']={'ok':True,'count':len(z['rows'])}
except Exception as exc: status['00406A']={'ok':False,'error':str(exc)}
try:
 from html.parser import HTMLParser
 class Text(HTMLParser):
  def __init__(self): super().__init__(); self.parts=[]
  def handle_data(self,s): self.parts.append(s)
 url='https://www.twse.com.tw/zh/ETFortune/etfInfo/00406A'; t=Text(); t.feed(fetch_text(url)); s=' '.join(' '.join(t.parts).split()); m=re.search(r'資產規模[（(]億元[）)]\s*([0-9,.]+)',s)
 if not m or '00406A' not in s: raise ValueError('Fund size not recognized')
 save('00406A-size.json',{'source':url,'fetched':now,'size':float(m[1].replace(',',''))}); status['fund_size']={'ok':True,'count':1}
except Exception as exc: status['fund_size']={'ok':False,'error':str(exc)}
(root/'status.json').write_text(json.dumps({'attempt':now,'sources':status},ensure_ascii=False),encoding='utf8')
print(status)
