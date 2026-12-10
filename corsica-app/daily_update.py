#!/usr/bin/env python3
"""Daily runner. Adapter is supplied separately by a legitimate API provider."""
import json, os, sqlite3, subprocess, sys
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parent
DB=ROOT/'tarifs.sqlite3'
def connection():
    c=sqlite3.connect(DB,timeout=30); c.row_factory=sqlite3.Row; return c

def init(c):
    c.execute('''CREATE TABLE IF NOT EXISTS refresh_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, message TEXT NOT NULL DEFAULT '', provider TEXT NOT NULL DEFAULT '', count INTEGER NOT NULL DEFAULT 0)''')
    cols={r['name'] for r in c.execute('PRAGMA table_info(quotes)')}
    for name, definition in [('refresh_id','INTEGER'),('offer_key',"TEXT NOT NULL DEFAULT ''")]:
        if name not in cols: c.execute(f'ALTER TABLE quotes ADD COLUMN {name} {definition}')

def now(): return datetime.now().astimezone().isoformat(timespec='seconds')
def required_config():
    adapter=os.getenv('CORSICA_ADAPTER','').strip(); h=os.getenv('CORSICA_HEIGHT_CM','199').strip(); l=os.getenv('CORSICA_LENGTH_CM','413.8').strip()
    if not adapter or not h or not l: raise ValueError('Configuration manquante : adaptateur, hauteur et longueur du véhicule.')
    if not Path(adapter).is_file(): raise ValueError('Fichier adaptateur introuvable.')
    height=float(h); length=float(l)
    if not 100<=height<=400 or not 200<=length<=1000: raise ValueError('Dimensions véhicule invalides (centimètres).')
    return adapter,height,length

def run():
    with connection() as c:
        init(c); cur=c.execute("INSERT INTO refresh_runs(started_at,status) VALUES (?,?)",(now(),'en cours')); rid=cur.lastrowid
    try:
        adapter,h,l=required_config()
        out=[(date(2027,7,19)+timedelta(days=i)).isoformat() for i in range(-2,3)]
        back=[(date(2027,8,7)+timedelta(days=i)).isoformat() for i in range(-2,3)]
        queries=[{'direction':d,'port':p,'date':day} for d,days in [('aller',out),('retour',back)] for p in ['Marseille','Savone'] for day in days]
        request={'version':1,'queries':queries,'round_trip_dates':{'outbound':out,'return':back},'party':{'adults':2,'children_ages':[6,4]},'vehicle':{'model':'SEAT Arona','roof_box':True,'height_cm':h,'length_cm':l},'cabin_required_each_leg':True,'currency':'EUR'}
        process=subprocess.run([sys.executable, adapter],input=json.dumps(request,ensure_ascii=False),text=True,capture_output=True,timeout=600,env=os.environ)
        if process.returncode: raise ValueError('L’adaptateur a échoué. Consultez sa configuration et les journaux locaux.')
        result=json.loads(process.stdout)
        provider=result.get('provider','').strip()
        if not provider or len(provider)>100: raise ValueError('Identifiant fournisseur invalide.')
        # No successful run if the adapter admits partial or unverified coverage.
        required={(x['direction'],x['port'],x['date']) for x in queries}
        coverage=result.get('coverage',[])
        covered={(x['direction'],x['port'],x['date']) for x in coverage if x.get('complete') is True}
        if not required.issubset(covered): raise ValueError('Recherche incomplète : les 20 recherches aller/retour doivent être confirmées ou reconnues comme sans desserte.')
        offers=result.get('offers')
        if not isinstance(offers,list) or len(offers)>10000: raise ValueError('Liste des offres invalide.')
        seen=set(); records=[]
        for x in offers:
            key=x['offer_key']; direction=x['direction']; port=x['port']; dep=x['departure_date']; time=x['departure_time']; price=float(x['price']); company=x['company']; source=x['source']; retdate=x.get('return_date',''); rettime=x.get('return_time',''); retport=x.get('return_port',''); notes=x.get('notes','')
            if not isinstance(key,str) or not key or len(key)>200 or key in seen: raise ValueError('Identifiant d’offre manquant, dupliqué ou trop long.')
            seen.add(key)
            if direction not in ('aller','retour','ar') or port not in ('Marseille','Savone') or (direction=='aller' and dep not in out) or (direction=='retour' and dep not in back) or (direction=='ar' and (dep not in out or retdate not in back or retport not in ('Marseille','Savone'))): raise ValueError('Itinéraire ou date hors recherche.')
            datetime.strptime(time,'%H:%M')
            if direction=='ar': datetime.strptime(rettime,'%H:%M')
            else: retdate=rettime=retport=''
            if not (0<price<100000) or x.get('currency')!='EUR' or x.get('cabin_included') is not True or x.get('full_party_and_vehicle') is not True: raise ValueError('Prix ou configuration incomplets.')
            if not isinstance(company,str) or not company.strip() or len(company)>100 or not isinstance(notes,str) or len(notes)>500: raise ValueError('Détails invalides.')
            u=urlparse(source)
            if u.scheme not in ('http','https') or not u.netloc or len(source)>1000: raise ValueError('URL source invalide.')
            records.append((direction,port,company,dep,time,price,'Cabine',source,notes,now(),'voyage',retdate,rettime,retport,rid,key))
        with connection() as c:
            c.executemany('''INSERT INTO quotes(direction,port,company,departure_date,departure_time,price,accommodation,source,notes,checked_at,kind,return_date,return_time,return_port,refresh_id,offer_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',records)
            c.execute('UPDATE refresh_runs SET status=?, finished_at=?, message=?, provider=?, count=? WHERE id=?',('succès',now(),'Recherche terminée',provider,len(records),rid))
        print('Actualisation terminée :',len(records),'offres.'); return 0
    except Exception as exc:
        # Never write adapter output, credentials, or raw exception data to database or UI.
        message=str(exc) if isinstance(exc,(ValueError,KeyError,subprocess.TimeoutExpired)) else 'Erreur de traitement de l’adaptateur.'
        if len(message)>300: message=message[:300]
        with connection() as c: c.execute('UPDATE refresh_runs SET status=?, finished_at=?, message=? WHERE id=?',('échec',now(),message,rid))
        print('Échec :', message, file=sys.stderr); return 1
if __name__=='__main__': sys.exit(run())
