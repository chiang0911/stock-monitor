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
(root/'status.json').write_text(json.dumps({'attempt':now,'sources':status},ensure_ascii=False),encoding='utf8')
print(status)
