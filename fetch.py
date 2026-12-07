import json, urllib.request, pathlib, datetime
from zoneinfo import ZoneInfo
root=pathlib.Path('data'); root.mkdir(exist_ok=True)
urls={'options':'https://openapi.taifex.com.tw/v1/DailyMarketReportOpt','futures':'https://openapi.taifex.com.tw/v1/DailyMarketReportFut','institutions':'https://openapi.taifex.com.tw/v1/MarketDataOfMajorInstitutionalTradersDetailsOfCallsAndPutsBytheDate','index':'https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX'}
status={}; now=datetime.datetime.now(ZoneInfo('Asia/Taipei')).isoformat()
for key,url in urls.items():
 try:
  req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'})
  with urllib.request.urlopen(req,timeout=45) as r: rows=json.load(r)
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
# Independent ETF source; never overwrite last successful snapshot on failure.
try:
 from html.parser import HTMLParser
 import re
 class Tables(HTMLParser):
  def __init__(self): super().__init__(); self.tables=[]; self.t=None; self.row=None; self.cell=None
  def handle_starttag(self,tag,attrs):
   if tag=='table': self.t=[]
   elif tag=='tr' and self.t is not None: self.row=[]
   elif tag in ('td','th') and self.row is not None: self.cell=[]
  def handle_data(self,data):
   if self.cell is not None: self.cell.append(data)
  def handle_endtag(self,tag):
   if tag in ('td','th') and self.cell is not None: self.row.append(' '.join(''.join(self.cell).split())); self.cell=None
   elif tag=='tr' and self.row is not None: self.t.append(self.row); self.row=None
   elif tag=='table' and self.t is not None: self.tables.append(self.t); self.t=None
 url='https://www.stockintelli.com/stock/00406A/etf/holdings'
 req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'text/html'})
 with urllib.request.urlopen(req,timeout=45) as r: html=r.read().decode('utf-8')
 parser=Tables(); parser.feed(html)
 def number(s):
  m=re.fullmatch(r'([+-]?[0-9,]+)\s*(?:口)?',s.strip()); return int(m[1].replace(',','')) if m else None
 def extract(t,fields):
  h=t[0]; idx=[next((i for i,x in enumerate(h) if x==k),-1) for k in fields]
  if -1 in idx: return []
  return [dict(zip(fields,[r[i] for i in idx])) for r in t[1:] if len(r)>max(idx)]
 futures=[]; options=[]; stocks=[]
 for t in parser.tables:
  if not t: continue
  futures+=extract(t,['標的名稱','契約代碼','口數','權重','資料日期'])
  options+=extract(t,['標的名稱','契約代碼','到期月份／到期日','Call / Put','數量','權重'])
  if any('股票' in h or '股名' in h for h in t[0]) and any('權重' in h for h in t[0]): stocks.append(t)
 dates={r['資料日期'] for r in futures}
 if not futures or not options or len(dates)!=1: raise ValueError('ETF tables or date not recognized; previous snapshot retained')
 date=next(iter(dates)); datetime.date.fromisoformat(date)
 for r in futures: r['quantity']=number(r['口數'])
 for r in options: r['quantity']=number(r['數量'])
 if any(r['quantity'] is None for r in futures+options): raise ValueError('invalid contract quantity')
 payload={'fetched':now,'source':url,'date':date,'options_date_verified':False,'futures':futures,'options':options,'stocks':stocks}
 (root/'00406A.json').write_text(json.dumps(payload,ensure_ascii=False),encoding='utf8')
 folder=root/'history'/date.replace('-',''); folder.mkdir(parents=True,exist_ok=True)
 (folder/'00406A.json').write_text(json.dumps(payload,ensure_ascii=False),encoding='utf8')
 history=[]
 for path in sorted((root/'history').glob('*/00406A.json')):
  z=json.loads(path.read_text(encoding='utf8')); history.append({'date':z['date'],'futures':sum(r['quantity'] for r in z['futures'] if r['quantity']>0),'sc':sum(-r['quantity'] for r in z['options'] if r['quantity']<0 and r['Call / Put'] in ('買權','Call','C'))})
 (root/'00406A-history.json').write_text(json.dumps(history,ensure_ascii=False),encoding='utf8')
 status['00406A']={'ok':True,'count':len(futures)+len(options)}
except Exception as exc: status['00406A']={'ok':False,'error':str(exc)}
(root/'status.json').write_text(json.dumps({'attempt':now,'sources':status},ensure_ascii=False),encoding='utf8')
print(status)
