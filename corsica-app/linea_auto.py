"""Planificateur de devis Corsica Linea, non officiel ; crée des dossiers provisoires.
Aucun paiement ni confirmation. Un incident de déverrouillage suspend la collecte.
"""
import sqlite3, time, re
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode
import corsica_linea, fenetres

DB=Path(__file__).resolve().parent/'tarifs.sqlite3'
PROVIDER='Corsica Linea / suivi automatique'
SOURCE='https://www.corsicalinea.com/tsw/search/'
# La grille du site affiche 5 jours centrés sur la date recherchée : plusieurs recherches couvrent les fenêtres.
WINDOWS=[('aller',date(2027,7,17),'CONTINENT_CORSE','MRS','BIA','MARSEILLE','BASTIA'),('aller',date(2027,7,21),'CONTINENT_CORSE','MRS','BIA','MARSEILLE','BASTIA'),('retour',date(2027,8,5),'CORSE_CONTINENT','BIA','MRS','BASTIA','MARSEILLE')]

def now():return datetime.now().astimezone().isoformat(timespec='seconds')
def connection():
 c=sqlite3.connect(DB,timeout=30);c.row_factory=sqlite3.Row;return c

def init(c):
 c.execute('''CREATE TABLE IF NOT EXISTS linea_auto_state (id INTEGER PRIMARY KEY CHECK(id=1), active INTEGER NOT NULL DEFAULT 0, paused INTEGER NOT NULL DEFAULT 0, unsafe INTEGER NOT NULL DEFAULT 0, updated_at TEXT, message TEXT NOT NULL DEFAULT '')''')
 c.execute('INSERT OR IGNORE INTO linea_auto_state (id) VALUES (1)')

def state_update(**kwargs):
 allowed={'active','paused','unsafe','updated_at','message'}
 if not set(kwargs)<=allowed:raise ValueError('champ invalide')
 with closing(connection()) as c, c:
  c.execute('UPDATE linea_auto_state SET '+','.join(k+'=?' for k in kwargs)+' WHERE id=1',tuple(kwargs.values()))

def begin():
 with closing(connection()) as c:
  c.execute('BEGIN IMMEDIATE');init(c)
  state=c.execute('SELECT * FROM linea_auto_state WHERE id=1').fetchone()
  if state['active'] or state['paused']:
   c.rollback();return None
  c.execute('UPDATE linea_auto_state SET active=1,unsafe=0,updated_at=?,message=? WHERE id=1',(now(),'Recherche en cours : dossiers provisoires possibles.'))
  run=c.execute("INSERT INTO refresh_runs(started_at,status,provider) VALUES(?,'en cours',?)",(now(),PROVIDER)).lastrowid
  c.commit();return run

def tasks():
 result=[];seen=set()
 for direction,center,route,origin,dest,portfrom,portto in WINDOWS:
  values=corsica_linea.query(center.isoformat(),route)
  for v in values:
   if (v.get('portFromCode'),v.get('portToCode'))!=(origin,dest):continue
   dt=datetime.fromisoformat(v['departureDate']);delta=(dt.date()-center).days
   if abs(delta)>2 or dt.date() not in (fenetres.ALLER if direction=='aller' else fenetres.RETOUR):continue
   if not isinstance(v.get('bookable'),bool) or not isinstance(v.get('hasSpaceForVehicles'),bool) or not isinstance(v.get('availableCabinCount'),int):raise ValueError('Disponibilités inconnues')
   if not v['bookable'] or not v['hasSpaceForVehicles'] or v['availableCabinCount']==0:continue
   pkg=v.get('pkgKey');ship=v.get('shipName');shipcode=v.get('shipCode')
   if not all(isinstance(x,str) and x for x in (pkg,ship,shipcode)):raise ValueError('Départ invalide')
   if pkg in seen:continue  # même départ vu par deux recherches qui se chevauchent
   seen.add(pkg);result.append({'direction':direction,'center':center.isoformat(),'date':dt.date().isoformat(),'time':dt.strftime('%H:%M'),'route':route,'from':portfrom,'to':portto,'pkg':pkg,'ship':ship,'shipcode':shipcode,'column':delta+3})
 if len(result)>20:raise ValueError('Trop de traversées ; limite de sécurité atteinte')
 if not all(any(t['direction']==direction for t in result) for direction in ('aller','retour')):raise ValueError('Aucune traversée exploitable dans un sens ; couverture non confirmée')
 return sorted(result,key=lambda x:(x['direction'],x['date'],x['time']))

def verify(a,task,cabin_code):
 v=a.get('outwardVoyage') or {}; inv=a.get('invoice') or {}
 if a.get('currencyKey')!='EUR' or a.get('returnVoyage') or v.get('pkgKey')!=task['pkg'] or v.get('departureDateTime','')[:16]!=task['date']+'T'+task['time'] or (v.get('portFrom'),v.get('portTo'))!=(task['from'],task['to']):raise ValueError('Mauvais trajet')
 ps=v.get('passengers') or [];vs=v.get('vehicles') or [];ins=v.get('installations') or []
 if sorted(x.get('ageCategory','') for x in ps)!=['ADULT','ADULT','CHILD','CHILD'] or len(vs)!=1 or len(ins)!=1:raise ValueError('Composition inconnue')
 car=vs[0];dim=car.get('dimension') or {};cab=ins[0]
 if (car.get('priceCategory'),car.get('maker'),car.get('model'),car.get('fuelType'))!=('CAR','SEAT','ARONA','ESSENCE') or dim.get('height')!=1.99 or not isinstance(dim.get('length'),(float,int)) or dim['length']<4.138:raise ValueError('Véhicule non confirmé')
 if cab.get('code')!=cabin_code or cab.get('type')!='CABINE' or cab.get('capacity',0)<4 or cab.get('occupancy')!=4 or any(not p.get('hasInstallation') or p.get('installationSeqN')!=cab.get('seqN') for p in ps):raise ValueError('Cabine non confirmée pour 4')
 total=inv.get('grandTotal')
 if isinstance(total,bool) or not isinstance(total,(int,float)) or not 0<total<100000:raise ValueError('Prix invalide')
 return round(total,2)

def quote(browser, task):
 ctx=browser.new_context(locale='fr-FR');page=ctx.new_page();holder=[];started=False;unlocked=False
 page.add_locator_handler(page.locator('[data-testid=widget-container]'),lambda dialog:dialog.get_by_text('Continuer sans accepter').first.click(timeout=5000))
 def capture(r):
  if r.url=='https://www.corsicalinea.com/tsw/api/reservations' and r.request.method=='POST' and r.status==200:
   try:
    k=r.json().get('key')
    if isinstance(k,str) and k:holder.append(k)
   except Exception:pass
 page.on('response',capture)
 try:
  url=SOURCE+'departure/crossing?'+urlencode({'route':task['route'],'vehicles':'CAR','outwardDate':task['center'],'passengers':'ADULT,ADULT,CHILD,CHILD'},safe=',')
  page.goto(url,wait_until='domcontentloaded',timeout=60000)
  table=page.locator('table.matrix.desktop-only');table.locator('tbody tr').first.wait_for(timeout=50000)
  # Matrix has 5 date columns centred on search date. Verify heading day and year.
  from playwright.sync_api import expect
  day=date.fromisoformat(task['date'])
  # Calendar may render after the rows; wait for the expected date, never select a placeholder.
  expect(table.locator('thead th').nth(task['column'])).to_contain_text(re.compile(r'\b'+str(day.day)+r'\b.*\b'+str(day.year)+r'\b'),timeout=30000)
  row=table.locator('tbody tr').filter(has=page.locator('app-matrix-title .start-port',has_text=task['from'])).filter(has=page.locator('app-matrix-title .end-port',has_text=task['to']))
  if row.count()!=1:raise ValueError('Ligne du port inattendue')
  cards=row.locator('td').nth(task['column']).locator('app-matrix-item').filter(has_text=task['ship']).filter(has_text=task['time'])
  if cards.count()!=1:raise ValueError('Départ non identifiable dans la grille')
  cards.first.click()
  # Persist the uncertainty before the side effect. A crash stops future runs.
  state_update(unsafe=1,updated_at=now(),message='Dossier provisoire en cours ; déverrouillage à confirmer.')
  started=True
  page.get_by_role('button',name='Etape suivante').click();page.locator('select[formcontrolname=maker]').wait_for(timeout=50000)
  if len(holder)!=1:raise ValueError('Dossier provisoire non identifié')
  base='https://www.corsicalinea.com/tsw/api/reservations/'+holder[0]
  r=ctx.request.get(base,timeout=20000)
  if not r.ok or (r.json().get('outwardVoyage') or {}).get('pkgKey')!=task['pkg']:raise ValueError('Départ différent')
  page.locator('select[formcontrolname=maker]').select_option('SEAT')
  page.locator('select[formcontrolname=model] option[value=ARONA]').wait_for(state='attached',timeout=20000)
  page.locator('select[formcontrolname=model]').select_option('ARONA');page.locator('select[formcontrolname=fuel]').select_option('ESSENCE');page.wait_for_timeout(3000)
  page.get_by_text('J’embarque un élément sur le toit').click();page.locator('input[formcontrolname=height]').fill('1.99');page.locator('input[formcontrolname=height]').blur();page.wait_for_timeout(5000)
  r=ctx.request.get(base+'/installations?'+urlencode({'pkgKey':task['pkg']}),timeout=20000)
  if not r.ok:raise ValueError('Cabines inaccessibles')
  cabins=r.json()
  if not isinstance(cabins,list):raise ValueError('Cabines mal formées')
  allowed=[x for x in cabins if x.get('type')=='CABINE' and x.get('capacity')==4 and x.get('availableForSelling') is True and isinstance(x.get('availableUnits'),int) and x['availableUnits']>0 and isinstance(x.get('price'),(int,float)) and isinstance(x.get('description'),str) and isinstance(x.get('code'),str) and 'pmr' not in x['description'].lower()]
  if not allowed:
   # No suitable advertised 4-person cabin, not a successful complete quote.
   return None
  cab=min(allowed,key=lambda x:x['price']);desc=cab['description'];code=cab['code']
  item=page.get_by_text(desc,exact=True).first
  item.locator('xpath=ancestor::*[.//app-quantity-editor][1]').locator('app-quantity-editor button').last.click();page.wait_for_timeout(4000)
  r=ctx.request.get(base,timeout=20000)
  if not r.ok:raise ValueError('Récapitulatif inaccessible')
  value=verify(r.json(),task,code)
  return {'price':value,'code':code,'cabin_description':desc,'checked_at':now()}
 finally:
  if holder and len(holder)==1:
   try:
    resp=ctx.request.patch('https://www.corsicalinea.com/tsw/api/reservations/'+holder[0]+'/unlock',timeout=20000)
    unlocked=resp.status==204
   except Exception:pass
  try:ctx.close()
  finally:
   if started:
    if unlocked:state_update(unsafe=0,updated_at=now(),message='Déverrouillage HTTP 204 reçu ; relevé en cours.')
    else:
     state_update(paused=1,unsafe=1,updated_at=now(),message='Déverrouillage non confirmé ou dossier non identifié : suivi suspendu.')
     raise RuntimeError('Déverrouillage non confirmé ; collecte suspendue')

def sync():
 run=begin()
 if run is None:
  print('Corsica Linea : suivi actif ou suspendu.',flush=True);return False
 try:
  from playwright.sync_api import sync_playwright
  ts=tasks(); records=[]; seen=set()
  with sync_playwright() as p:
   browser=p.chromium.launch(headless=True)
   try:
    for t in ts:
     print('Corsica Linea :',t['direction'],t['date'],t['time'],flush=True)
     q=quote(browser,t)
     if q:
      key=f"{t['direction']}:{t['date'].replace('-','')}:{t['time']}:{t['shipcode']}:{q['code']}"
      if key in seen:raise ValueError('Offre en double')
      seen.add(key)
      note=f"{q['cabin_description']} ({q['code']}) pour 4 ; Arona essence 1,99 × 1,78 × 4,14 m ; enfants catégorie 2–11 ans, âges précis non transmis ; devis provisoire, conditions et disponibilité à confirmer."
      records.append((t['direction'],'Marseille','Corsica Linea · suivi automatique',t['date'],t['time'],q['price'],'Cabine',SOURCE,note[:500],q['checked_at'],'voyage','','','',run,key))
     time.sleep(2)
   finally:browser.close()
  with closing(connection()) as c, c:
   c.executemany('''INSERT INTO quotes(direction,port,company,departure_date,departure_time,price,accommodation,source,notes,checked_at,kind,return_date,return_time,return_port,refresh_id,offer_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',records)
   c.execute("UPDATE refresh_runs SET status='succès',finished_at=?,message=?,count=? WHERE id=?",(now(),f'{len(records)} devis complets sur {len(ts)} traversées testées ; cabine privée 4 places la moins chère proposée',len(records),run))
   c.execute("UPDATE linea_auto_state SET active=0,unsafe=0,updated_at=?,message='Relevé terminé.' WHERE id=1",(now(),))
  print('Corsica Linea :',len(records),'devis complets',flush=True);return True
 except Exception as e:
  with closing(connection()) as c, c:
   state=c.execute('SELECT unsafe,paused FROM linea_auto_state WHERE id=1').fetchone()
   pause=bool(state['unsafe'] or state['paused']);message='Suivi suspendu : vérifier le dossier provisoire.' if pause else 'Relevé incomplet ; dernière réussite conservée.'
   c.execute("UPDATE refresh_runs SET status='échec',finished_at=?,message=? WHERE id=?",(now(),message,run))
   c.execute('UPDATE linea_auto_state SET active=0,paused=?,updated_at=?,message=? WHERE id=1',(int(pause),now(),message))
  print('Corsica Linea : échec',type(e).__name__,message,flush=True);return False

def reset(force=False):
 # active=1 signifie collecte en cours, ou interrompue brutalement (serveur tué).
 # Sans --forcer, on refuse : l'utilisateur doit d'abord arrêter le serveur et vérifier les dossiers.
 with closing(connection()) as c, c:
  init(c);s=c.execute('SELECT active,unsafe FROM linea_auto_state WHERE id=1').fetchone()
  if s['active'] and not force:raise RuntimeError('Collecte marquée active : si le serveur tourne, arrêtez-le. Si elle a été interrompue, vérifiez les dossiers provisoires puis relancez avec --forcer.')
  c.execute("UPDATE linea_auto_state SET active=0,paused=0,unsafe=0,updated_at=?,message='Pause levée manuellement après vérification.' WHERE id=1",(now(),))
if __name__=='__main__':
 import sys
 if sys.argv[1:2]==['--reinitialiser-apres-verification'] and set(sys.argv[2:])<={'--forcer'}:
  # Only with server stopped; explicitly acknowledges potential unfinished holds.
  force='--forcer' in sys.argv[2:]
  try:reset(force=force)
  except RuntimeError as e:
   print(e);raise SystemExit(2)
  print('Pause levée après vérification.');raise SystemExit(0)
 raise SystemExit(0 if sync() else 1)
