"""Public Ferryhopper itinerary widget: schedules only; not family price quotes."""
import json, sqlite3, time, urllib.request, urllib.parse
from datetime import datetime,date,timedelta
from pathlib import Path
DB=Path(__file__).resolve().parent/'tarifs.sqlite3'
BASE='https://microapi.ferryhopper.com/api/widgets/v2/itineraries'
SOURCE='https://www.ferryhopper.com/fr/ferry-routes/direct/savona-bastia'
def now():return datetime.now().astimezone().isoformat(timespec='seconds')
def init(c):
 c.execute('CREATE TABLE IF NOT EXISTS fh_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, message TEXT NOT NULL DEFAULT "")')
 c.execute('''CREATE TABLE IF NOT EXISTS fh_sailings(run_id INTEGER NOT NULL, direction TEXT NOT NULL, departure_date TEXT NOT NULL, departure_time TEXT NOT NULL, arrival_date TEXT NOT NULL, arrival_time TEXT NOT NULL, cabins INTEGER, garage INTEGER, source_url TEXT NOT NULL)''')
def get_day(origin,dest,day):
 params={'lang':'fr','depStation':origin,'arrStation':dest,'depDate':day,'currency':'EUR','bookingPlatform':'WEB'}
 req=urllib.request.Request(BASE+'?'+urllib.parse.urlencode(params),headers={'User-Agent':'CorsicaMarket/1.0 (personal itinerary search)','Accept':'application/json'})
 with urllib.request.urlopen(req,timeout=25) as r:
  if 'application/json' not in r.headers.get('Content-Type',''):raise ValueError('Non-JSON')
  b=r.read(2_000_001)
  if len(b)>2_000_000:raise ValueError('Réponse trop grande')
  d=json.loads(b)
  if not isinstance(d,dict) or not isinstance(d.get('trips'),list):raise ValueError('Format inconnu')
  if d.get('resultsFailed') not in (0,None) or (isinstance(d.get('expectedResults'),int) and d.get('resultsParsed',0)<d['expectedResults']):raise ValueError('Résultat partiel')
  return d['trips']
def sync():
 with sqlite3.connect(DB,timeout=30) as c:
  init(c);run=c.execute("INSERT INTO fh_runs(started_at,status) VALUES (?,?)",(now(),'en cours')).lastrowid
 try:
  records=[]
  for direction,center,origin,dest in [('aller',date(2027,7,19),'SVN','BIA'),('retour',date(2027,8,7),'BIA','SVN')]:
   for delta in range(-2,3):
    day=(center+timedelta(days=delta)).strftime('%Y%m%d')
    trips=get_day(origin,dest,day)
    for x in trips:
     if x.get('company')!='COF' or x.get('origin')!=origin or x.get('destination')!=dest or not x.get('available'):continue
     dep=x['departure']; arr=x['arrival']; dt=datetime.strptime(dep['date']+' '+dep['time'],'%Y%m%d %H:%M'); at=datetime.strptime(arr['date']+' '+arr['time'],'%Y%m%d %H:%M')
     if dt.date().strftime('%Y%m%d')!=day:raise ValueError('Date inattendue')
     cabin=x.get('cabins');garage=x.get('garaze')
     if cabin not in (True,False,None) or garage not in (True,False,None):raise ValueError('Indicateur invalide')
     link='https://www.ferryhopper.com/fr/booking/results?'+urllib.parse.urlencode({'itinerary':origin+','+dest,'dates':day},safe=',')
     records.append((run,direction,dt.date().isoformat(),dt.strftime('%H:%M'),at.date().isoformat(),at.strftime('%H:%M'),None if cabin is None else int(cabin),None if garage is None else int(garage),link))
    time.sleep(.5)
  with sqlite3.connect(DB,timeout=30) as c:
   c.executemany('INSERT INTO fh_sailings VALUES(?,?,?,?,?,?,?,?,?)',records);c.execute('UPDATE fh_runs SET status=?,finished_at=?,message=? WHERE id=?',('succès',now(),f'{len(records)} traversées repérées',run))
  print('Ferryhopper :',len(records),'traversées Corsica Ferries',flush=True)
 except Exception as e:
  with sqlite3.connect(DB,timeout=30) as c:c.execute('UPDATE fh_runs SET status=?,finished_at=?,message=? WHERE id=?',('échec',now(),'Recherche indisponible ou réponse incomplète ; voir Ferryhopper.',run))
  print('Ferryhopper : échec',type(e).__name__,flush=True)
if __name__=='__main__':sync()
