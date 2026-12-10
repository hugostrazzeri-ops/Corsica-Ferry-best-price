"""Unofficial read-only search of the Corsica Linea public booking frontend.
Base prices are preliminary; NEVER import them as complete cabin quotes.
"""
import json, urllib.request, sqlite3
from datetime import datetime, date
from pathlib import Path
DB=Path(__file__).resolve().parent/'tarifs.sqlite3'
ENDPOINT='https://www.corsicalinea.com/tsw/api/departures/search'
SOURCE='https://www.corsicalinea.com/tsw/search/'
def init(c):
 c.execute('CREATE TABLE IF NOT EXISTS linea_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, message TEXT NOT NULL DEFAULT "")')
 c.execute('''CREATE TABLE IF NOT EXISTS linea_offers (run_id INTEGER NOT NULL, pkg_key TEXT NOT NULL, direction TEXT NOT NULL, departure TEXT NOT NULL, arrival TEXT NOT NULL, ship TEXT NOT NULL, price REAL NOT NULL, bookable INTEGER NOT NULL, cabin_count INTEGER, vehicle_space INTEGER, PRIMARY KEY(run_id,pkg_key))''')
def now(): return datetime.now().astimezone().isoformat(timespec='seconds')
def query(day,route):
 payload={'searchDate':day,'routeGroup':route,'passengers':[{'ageCategory':a} for a in ('ADULT','ADULT','CHILD','CHILD')],'vehiclePriceCategories':['CAR'],'referral':None}
 req=urllib.request.Request(ENDPOINT,data=json.dumps(payload).encode(),headers={'Accept':'application/json','Content-Type':'application/json','User-Agent':'CorsicaMarket/1.0 (personal comparison; read-only)','Origin':'https://www.corsicalinea.com','Referer':SOURCE},method='POST')
 with urllib.request.urlopen(req,timeout=30) as r:
  if 'application/json' not in r.headers.get('Content-Type',''): raise ValueError('Réponse inattendue')
  body=r.read(2_000_001)
  if len(body)>2_000_000: raise ValueError('Réponse trop volumineuse')
  data=json.loads(body)
  if not isinstance(data,list): raise ValueError('Format de réponse inattendu')
  return data
def sync():
 stamp=now()
 with sqlite3.connect(DB,timeout=30) as c:
  init(c);run=c.execute("INSERT INTO linea_runs(started_at,status) VALUES (?,?)",(stamp,'en cours')).lastrowid
 try:
  records=[];keys=set()
  for direction,day,route,ports in [('aller','2027-07-19','CONTINENT_CORSE',('MRS','BIA')),('retour','2027-08-07','CORSE_CONTINENT',('BIA','MRS'))]:
   target=date.fromisoformat(day)
   for x in query(day,route):
    if (x.get('portFromCode'),x.get('portToCode'))!=ports: continue
    dep=x.get('departureDate');arr=x.get('arrivalDate');dt=datetime.fromisoformat(dep);datetime.fromisoformat(arr)
    if abs((dt.date()-target).days)>2: continue
    key=x.get('pkgKey');price=x.get('price');ship=x.get('shipName','')
    if not isinstance(key,str) or key in keys or not isinstance(price,(float,int)) or isinstance(price,bool) or not 0<price<100000 or not isinstance(ship,str):raise ValueError('Données d’offre incohérentes')
    if not isinstance(x.get('bookable'),bool):raise ValueError('Statut de réservation manquant')
    cabin=x.get('availableCabinCount');vehicle=x.get('hasSpaceForVehicles')
    if cabin is not None and (not isinstance(cabin,int) or isinstance(cabin,bool) or cabin<0):raise ValueError('Nombre de cabines incohérent')
    if vehicle is not None and not isinstance(vehicle,bool):raise ValueError('Disponibilité véhicule incohérente')
    keys.add(key);records.append((run,key,direction,dep,arr,ship,float(price),int(x['bookable']),cabin,None if vehicle is None else int(vehicle)))
  with sqlite3.connect(DB,timeout=30) as c:
   c.executemany('INSERT INTO linea_offers VALUES(?,?,?,?,?,?,?,?,?,?)',records)
   c.execute('UPDATE linea_runs SET status=?,finished_at=?,message=? WHERE id=?',('succès',now(),f'{len(records)} traversées relevées',run))
  print('Corsica Linea :',len(records),'prix indicatifs',flush=True)
 except Exception as e:
  with sqlite3.connect(DB,timeout=30) as c:c.execute('UPDATE linea_runs SET status=?,finished_at=?,message=? WHERE id=?',('échec',now(),'Source indisponible ou réponse non reconnue ; vérifier le site.',run))
  print('Corsica Linea : échec de recherche',type(e).__name__,flush=True)
if __name__=='__main__':sync()
