"""Imports public GTFS timetables, not fare quotes."""
import csv, io, zipfile, urllib.request, sqlite3
from datetime import datetime, date, timedelta
from pathlib import Path
DB=Path(__file__).resolve().parent/'tarifs.sqlite3'
SOURCES={
 'Corsica Linea':{'url':'https://www.data.gouv.fr/api/1/datasets/r/13977931-86ae-4b7a-9598-d222333a5fbd','page':'https://transport.data.gouv.fr/datasets/programme-des-rotations-corsica-linea','stops':{'MRS':'Marseille','BIA':'Bastia'}},
 'Corsica Ferries':{'url':'https://www.data.gouv.fr/api/1/datasets/r/b95d6838-1143-4653-840f-eebc33c16fa7','page':'https://transport.data.gouv.fr/datasets/programme-des-rotations-corsica-ferries','stops':{'Savone':'Savone','Bastia':'Bastia'}}}
def init(c):
 c.execute('CREATE TABLE IF NOT EXISTS sailings (company TEXT, trip_id TEXT, departure_date TEXT, departure_time TEXT, arrival_date TEXT, arrival_time TEXT, origin TEXT, destination TEXT, checked_at TEXT, PRIMARY KEY(company,trip_id,departure_date))')
 c.execute("CREATE TABLE IF NOT EXISTS sailing_status (company TEXT PRIMARY KEY, attempted_at TEXT NOT NULL, last_success TEXT, status TEXT NOT NULL, message TEXT NOT NULL, source TEXT NOT NULL)")
def rows(z,name):
 if name not in z.namelist(): return []
 with z.open(name) as f: return list(csv.DictReader(io.TextIOWrapper(f,encoding='utf-8-sig',newline='')))
def gtfs_dt(day,t):
 h,m,s=map(int,t.split(':')); return datetime.combine(day,datetime.min.time())+timedelta(hours=h,minutes=m,seconds=s)
def read_feed(cfg,company):
 req=urllib.request.Request(cfg['url'],headers={'User-Agent':'CorsicaMarket/1.0 (open GTFS reader)'})
 with urllib.request.urlopen(req,timeout=30) as r: content=r.read(10000001)
 if len(content)>10000000: raise ValueError('Fichier trop volumineux')
 z=zipfile.ZipFile(io.BytesIO(content))
 if sum(i.file_size for i in z.infolist())>50000000: raise ValueError('Archive trop volumineuse')
 trips=rows(z,'trips.txt'); times=rows(z,'stop_times.txt'); exceptions=rows(z,'calendar_dates.txt'); calendars=rows(z,'calendar.txt')
 if not trips or not times or not (exceptions or calendars): raise ValueError('Flux GTFS incomplet')
 # Include service dates one day earlier for GTFS times beyond 24:00.
 target_out={date(2027,7,19)+timedelta(days=i) for i in range(-2,3)}
 target_back={date(2027,8,7)+timedelta(days=i) for i in range(-2,3)}
 target=target_out|target_back
 service_dates=target|{d-timedelta(days=1) for d in target}
 active={}
 days=['monday','tuesday','wednesday','thursday','friday','saturday','sunday']
 for row in calendars:
  start=datetime.strptime(row['start_date'],'%Y%m%d').date();end=datetime.strptime(row['end_date'],'%Y%m%d').date()
  active[row['service_id']]={d for d in service_dates if start<=d<=end and row.get(days[d.weekday()])=='1'}
 for row in exceptions:
  d=datetime.strptime(row['date'],'%Y%m%d').date()
  if d not in service_dates: continue
  a=active.setdefault(row['service_id'],set())
  if row['exception_type']=='1': a.add(d)
  elif row['exception_type']=='2': a.discard(d)
 bytrip={}
 for st in times:
  bytrip.setdefault(st['trip_id'],[]).append(st)
 result=[]
 for tr in trips:
  ds=active.get(tr['service_id'],set())
  if not ds: continue
  stops=sorted(bytrip.get(tr['trip_id'],[]),key=lambda x:int(x['stop_sequence']))
  # Direct sailings only: first and last terminal, no invented connections.
  if len(stops)!=2: continue
  origin=cfg['stops'].get(stops[0]['stop_id']);dest=cfg['stops'].get(stops[-1]['stop_id'])
  if (origin,dest) not in [('Marseille','Bastia'),('Bastia','Marseille'),('Savone','Bastia'),('Bastia','Savone')]: continue
  for day in ds:
   dep=gtfs_dt(day,stops[0]['departure_time']);arr=gtfs_dt(day,stops[-1]['arrival_time'])
   if dep.date() not in (target_out if dest=='Bastia' else target_back): continue
   result.append((company,tr['trip_id'],dep.date().isoformat(),dep.strftime('%H:%M'),arr.date().isoformat(),arr.strftime('%H:%M'),origin,dest))
 dates=[r['date'] for r in exceptions if r.get('exception_type')=='1' and r.get('date')]+[r['end_date'] for r in calendars if r.get('end_date')]
 latest=max(dates) if dates else ''
 return result,latest

def sync():
 for company,cfg in SOURCES.items():
  stamp=datetime.now().astimezone().isoformat(timespec='seconds')
  try:
   found,latest=read_feed(cfg,company)
   with sqlite3.connect(DB,timeout=30) as c:
    init(c);c.execute('DELETE FROM sailings WHERE company=?',(company,));c.executemany('INSERT INTO sailings VALUES (?,?,?,?,?,?,?,?,?)',[(*r,stamp) for r in found]);c.execute('''INSERT INTO sailing_status(company,attempted_at,last_success,status,message,source) VALUES(?,?,?,?,?,?) ON CONFLICT(company) DO UPDATE SET attempted_at=excluded.attempted_at,last_success=excluded.last_success,status=excluded.status,message=excluded.message,source=excluded.source''',(company,stamp,stamp,'succès',str(len(found))+' horaires trouvés ; dernière date du fichier : '+(latest[:4]+'-'+latest[4:6]+'-'+latest[6:] if latest else 'inconnue'),cfg['page']))
   print(company,len(found),'horaires',flush=True)
  except Exception as e:
   with sqlite3.connect(DB,timeout=30) as c:
    init(c);c.execute('''INSERT INTO sailing_status(company,attempted_at,last_success,status,message,source) VALUES(?,?,NULL,?,?,?) ON CONFLICT(company) DO UPDATE SET attempted_at=excluded.attempted_at,status=excluded.status,message=excluded.message''',(company,stamp,'échec','Impossible de récupérer ou lire le fichier',cfg['page']))
   print(company,'échec',str(e),flush=True)
if __name__=='__main__': sync()
