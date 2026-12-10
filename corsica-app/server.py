from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
import sqlite3, json, os, re
from urllib.parse import urlparse, parse_qs
from datetime import datetime, date, timedelta
import threading, time, subprocess, sys
import daily_update, schedules, corsica_linea, ferryhopper, ferryhopper_quotes, ferryhopper_mcp, linea_auto
ROOT=os.path.dirname(os.path.abspath(__file__))
DB=os.path.join(ROOT,'tarifs.sqlite3')
# Les collecteurs internes partagent refresh_runs avec l'adaptateur externe : on les exclut
# pour que le planificateur et /api/status ne suivent que l'adaptateur.
ADAPTER_WHERE="provider NOT IN (?,?) AND provider NOT LIKE 'Corsica Linea / simulation ponctuelle%'"
def adapter_args(): return (ferryhopper_quotes.PROVIDER,linea_auto.PROVIDER)
def db():
    con=sqlite3.connect(DB); con.row_factory=sqlite3.Row; return con
with db() as c:
    c.execute('''CREATE TABLE IF NOT EXISTS quotes (id INTEGER PRIMARY KEY AUTOINCREMENT, direction TEXT NOT NULL, port TEXT NOT NULL, company TEXT NOT NULL, departure_date TEXT NOT NULL, departure_time TEXT NOT NULL, price REAL NOT NULL, accommodation TEXT NOT NULL, source TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', checked_at TEXT NOT NULL)''')
    cols={r['name'] for r in c.execute('PRAGMA table_info(quotes)')}
    for name,typ,default in [('kind','TEXT',"'voyage'"),('return_date','TEXT',"''"),('return_time','TEXT',"''"),('return_port','TEXT',"''")]:
        if name not in cols: c.execute(f'ALTER TABLE quotes ADD COLUMN {name} {typ} NOT NULL DEFAULT {default}')
with db() as c:
    daily_update.init(c); schedules.init(c); corsica_linea.init(c); ferryhopper.init(c); ferryhopper_mcp.init(c); linea_auto.init(c)

def scheduler():
    # Local computer must be awake and this process running. Runs at startup if today's run was missed.
    while True:
        try:
            if bool(os.getenv('CORSICA_ADAPTER','').strip()):
                today=datetime.now().astimezone().date().isoformat()
                with db() as c: last=c.execute("SELECT started_at FROM refresh_runs WHERE "+ADAPTER_WHERE+" ORDER BY id DESC LIMIT 1",adapter_args()).fetchone()
                if not last or last['started_at'][:10] != today:
                    subprocess.run([sys.executable, os.path.join(ROOT,'daily_update.py')], timeout=650)
        except Exception as e: print('Planification :',str(e),flush=True)
        time.sleep(60)

def schedule_scheduler():
    while True:
        try:
            today=datetime.now().astimezone().date().isoformat()
            with db() as c: rows=list(c.execute('SELECT attempted_at FROM sailing_status'))
            if len(rows)<len(schedules.SOURCES) or any(row['attempted_at'][:10]!=today for row in rows):
                schedules.sync()
        except Exception as e: print('Horaires :',str(e),flush=True)
        time.sleep(60)

def linea_scheduler():
    while True:
        try:
            today=datetime.now().astimezone().date().isoformat()
            with db() as c: row=c.execute('SELECT started_at FROM linea_runs ORDER BY id DESC LIMIT 1').fetchone()
            if not row or row['started_at'][:10]!=today: corsica_linea.sync()
        except Exception as e: print('Corsica Linea : erreur de planification',type(e).__name__,flush=True)
        time.sleep(60)

def fh_scheduler():
    while True:
        try:
            today=datetime.now().astimezone().date().isoformat()
            with db() as c: row=c.execute('SELECT started_at FROM fh_runs ORDER BY id DESC LIMIT 1').fetchone()
            if not row or row['started_at'][:10]!=today: ferryhopper.sync()
        except Exception as e: print('Ferryhopper : erreur de planification',type(e).__name__,flush=True)
        time.sleep(60)

def refresh_hours():
    # Limit load on an undocumented source. Fail closed to the conservative default.
    try:
        n=float(os.getenv('CORSICA_REFRESH_HOURS','24'))
        return n if 6 <= n <= 168 else 24.0
    except ValueError: return 24.0

def quote_due(last, now=None, hours=None):
    if not last: return True
    try:
        timestamp=datetime.fromisoformat(last)
        if timestamp.tzinfo is None: return True
        return (now or datetime.now().astimezone()) >= timestamp + timedelta(hours=hours or refresh_hours())
    except (ValueError, TypeError, OverflowError): return True

def fh_quote_scheduler():
    while True:
        try:
            with db() as c: row=c.execute('SELECT started_at FROM refresh_runs WHERE provider=? ORDER BY id DESC LIMIT 1',(ferryhopper_quotes.PROVIDER,)).fetchone()
            if quote_due(row['started_at'] if row else None): ferryhopper_quotes.sync()
        except Exception as e: print('Devis Ferryhopper : erreur de planification',type(e).__name__,flush=True)
        time.sleep(60)

def linea_auto_scheduler():
    while True:
        try:
            if os.getenv('CORSICA_LINEA_AUTO','1') != '0':
                with db() as c:
                    row=c.execute('SELECT started_at FROM refresh_runs WHERE provider=? ORDER BY id DESC LIMIT 1',(linea_auto.PROVIDER,)).fetchone()
                    state=c.execute('SELECT active,paused FROM linea_auto_state WHERE id=1').fetchone()
                # At most one full cycle every 24 hours, including after failure.
                if not state['active'] and not state['paused'] and quote_due(row['started_at'] if row else None,hours=24): linea_auto.sync()
        except Exception as e: print('Suivi Corsica Linea : erreur de planification',type(e).__name__,flush=True)
        time.sleep(60)

def mcp_scheduler():
    while True:
        try:
            today=datetime.now().astimezone().date().isoformat()
            with db() as c: row=c.execute('SELECT started_at FROM mcp_runs ORDER BY id DESC LIMIT 1').fetchone()
            if not row or row['started_at'][:10]!=today: ferryhopper_mcp.sync()
        except Exception as e: print('Ferryhopper MCP : erreur de planification',type(e).__name__,flush=True)
        time.sleep(60)

class Handler(SimpleHTTPRequestHandler):
    def __init__(self,*args,**kwargs): super().__init__(*args,directory=os.path.join(ROOT,'static'),**kwargs)
    def json(self, data, status=200):
        body=json.dumps(data,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if urlparse(self.path).path=='/api/linea-auto':
            with db() as c:
                state=c.execute('SELECT * FROM linea_auto_state WHERE id=1').fetchone()
                last=c.execute('SELECT * FROM refresh_runs WHERE provider=? ORDER BY id DESC LIMIT 1',(linea_auto.PROVIDER,)).fetchone()
                good=c.execute("SELECT * FROM refresh_runs WHERE provider=? AND status='succès' ORDER BY id DESC LIMIT 1",(linea_auto.PROVIDER,)).fetchone()
                counts=[dict(x) for x in c.execute('SELECT direction,COUNT(*) AS n,MIN(price) AS minimum FROM quotes WHERE refresh_id=? GROUP BY direction',(good['id'],))] if good else []
            return self.json({'enabled':os.getenv('CORSICA_LINEA_AUTO','1')!='0','state':dict(state),'last_attempt':dict(last) if last else None,'last_success':dict(good) if good else None,'counts':counts,'interval_hours':24,'notice':'Dossiers provisoires : déverrouillage tenté, libération effective non garantie. Cabine privée 4 places la moins chère proposée ; prix et conditions à confirmer.'})
        if urlparse(self.path).path=='/api/series-offres':
            with db() as c:
                rows=[dict(r) for r in c.execute("""WITH ranked AS (
                    SELECT r.provider,q.offer_key,q.direction,q.port,q.departure_date,q.departure_time,q.price,q.notes,q.source,q.refresh_id,
                    ROW_NUMBER() OVER (PARTITION BY r.provider,q.offer_key ORDER BY q.refresh_id DESC,q.id DESC) AS rn,
                    (SELECT MAX(r2.id) FROM refresh_runs r2 WHERE r2.provider=r.provider AND r2.status='succès') AS latest_id
                    FROM quotes q JOIN refresh_runs r ON r.id=q.refresh_id
                    WHERE r.provider IN (?,?) AND r.status='succès' AND q.offer_key<>''
                ) SELECT * FROM ranked WHERE rn=1 ORDER BY departure_date,departure_time,offer_key LIMIT 1000""",(ferryhopper_quotes.PROVIDER,linea_auto.PROVIDER))]
            for row in rows:
                row['seen_in_latest_success']=row['refresh_id']==row['latest_id']
                del row['rn'];del row['latest_id']
            return self.json({'offers':rows,'notice':'Liste historique ; une offre absente du dernier relevé ne doit pas être considérée disponible.'})
        if urlparse(self.path).path=='/api/series':
            params=parse_qs(urlparse(self.path).query)
            key=params.get('key',[''])[0]
            provider=params.get('provider',[ferryhopper_quotes.PROVIDER])[0]
            if provider not in (ferryhopper_quotes.PROVIDER,linea_auto.PROVIDER): return self.json({'error':'Fournisseur inconnu.'},400)
            if not key or len(key)>200: return self.json({'error':'Identifiant de traversée requis.'},400)
            with db() as c:
                rows=[dict(r) for r in c.execute("""SELECT r.id AS run_id,r.started_at,r.finished_at,r.status,
                    q.price,q.checked_at FROM refresh_runs r LEFT JOIN quotes q
                    ON q.refresh_id=r.id AND q.offer_key=? AND r.status='succès'
                    WHERE r.provider=? ORDER BY r.id DESC LIMIT 1000""",(key,provider))]
            rows.reverse()
            return self.json({'offer_key':key,'currency':'EUR','points':rows,'provider':provider,'refresh_hours':refresh_hours() if provider==ferryhopper_quotes.PROVIDER else 24,
                'notice':'Observation par relevé ; prix nul = échec ou offre absente, pas zéro euro. Série limitée aux 1000 derniers relevés.'})
        if urlparse(self.path).path=='/api/mcp-traversees':
            with db() as c:
                last=c.execute('SELECT * FROM mcp_runs ORDER BY id DESC LIMIT 1').fetchone()
                good=c.execute("SELECT * FROM mcp_runs WHERE status='succès' ORDER BY id DESC LIMIT 1").fetchone()
                rows=[dict(x) for x in c.execute('SELECT * FROM mcp_sailings WHERE run_id=? ORDER BY travel_date,departure',(good['id'],))] if good else []
            return self.json({'last_attempt':dict(last) if last else None,'last_success':dict(good) if good else None,'sailings':rows,'source':ferryhopper_mcp.DOC,'notice':'MCP officiel : horaires indicatifs ; aucun tarif familial personnalisé ni disponibilité garantie.'})
        if urlparse(self.path).path=='/api/variations':
            with db() as c:
                latest=c.execute("SELECT * FROM refresh_runs WHERE provider=? AND status='succès' ORDER BY id DESC LIMIT 1",(ferryhopper_quotes.PROVIDER,)).fetchone()
                attempt=c.execute('SELECT * FROM refresh_runs WHERE provider=? ORDER BY id DESC LIMIT 1',(ferryhopper_quotes.PROVIDER,)).fetchone()
                rows=[dict(r) for r in c.execute("""SELECT q.offer_key,q.direction,q.port,q.departure_date,q.departure_time,q.notes,q.price,q.source,
                  (SELECT q2.price FROM quotes q2 JOIN refresh_runs r2 ON r2.id=q2.refresh_id
                   WHERE q2.offer_key=q.offer_key AND r2.provider=? AND r2.status='succès' AND q2.refresh_id<q.refresh_id ORDER BY q2.refresh_id DESC LIMIT 1) AS previous_price,
                  (SELECT r2.finished_at FROM quotes q2 JOIN refresh_runs r2 ON r2.id=q2.refresh_id
                   WHERE q2.offer_key=q.offer_key AND r2.provider=? AND r2.status='succès' AND q2.refresh_id<q.refresh_id ORDER BY q2.refresh_id DESC LIMIT 1) AS previous_at
                  FROM quotes q WHERE q.refresh_id=? ORDER BY q.direction,q.price""",(ferryhopper_quotes.PROVIDER,ferryhopper_quotes.PROVIDER,latest['id']))] if latest else []
            try:
                threshold=float(os.getenv('CORSICA_ALERT_EUR','0'))
                if not 0 < threshold < 100000: threshold=None
            except ValueError: threshold=None
            for item in rows:
                item['delta']=round(item['price']-item['previous_price'],2) if item['previous_price'] is not None else None
                item['under_threshold']=threshold is not None and item['price']<=threshold
            return self.json({'last_success':dict(latest) if latest else None,'last_attempt':dict(attempt) if attempt else None,'threshold_eur_per_leg':threshold,'refresh_hours':refresh_hours(),'offers':rows,'notice':'Même traversée et code cabine uniquement ; dernière observation antérieure, pas nécessairement la veille. Seuil par trajet, aucune notification externe.'})
        if urlparse(self.path).path=='/api/quotes':
            with db() as c: rows=[dict(r) for r in c.execute('''SELECT q.*, (SELECT q2.price FROM quotes q2 JOIN refresh_runs r2 ON r2.id=q2.refresh_id WHERE q2.offer_key=q.offer_key AND r2.provider=r.provider AND r2.status='succès' AND q2.refresh_id<q.refresh_id ORDER BY q2.refresh_id DESC LIMIT 1) AS previous_price FROM quotes q LEFT JOIN refresh_runs r ON r.id=q.refresh_id WHERE (q.refresh_id IS NULL OR q.refresh_id IN (SELECT MAX(id) FROM refresh_runs WHERE status='succès' GROUP BY provider)) AND (r.provider IS NULL OR r.provider NOT IN ('Corsica Linea / simulation ponctuelle','Corsica Linea / simulation ponctuelle retour') OR NOT EXISTS (SELECT 1 FROM refresh_runs WHERE provider='Corsica Linea / suivi automatique' AND status='succès')) ORDER BY q.price, q.id DESC''')]
            return self.json(rows)
        if urlparse(self.path).path=='/api/analyse-ferries':
            with db() as c:
                attempt=c.execute('SELECT * FROM refresh_runs WHERE provider=? ORDER BY id DESC LIMIT 1',(ferryhopper_quotes.PROVIDER,)).fetchone()
                last=c.execute("SELECT * FROM refresh_runs WHERE provider=? AND status='succès' ORDER BY id DESC LIMIT 1",(ferryhopper_quotes.PROVIDER,)).fetchone()
                current=[dict(r) for r in c.execute('SELECT direction,COUNT(*) AS n,AVG(price) AS average, MIN(price) AS minimum FROM quotes WHERE refresh_id=? GROUP BY direction',(last['id'],))] if last else []
                history=[dict(r) for r in c.execute("SELECT substr(r.started_at,1,10) AS day,q.direction,COUNT(*) AS n,AVG(q.price) AS average,MIN(q.price) AS minimum FROM quotes q JOIN refresh_runs r ON r.id=q.refresh_id WHERE r.provider=? AND r.status='succès' AND r.id IN (SELECT MAX(id) FROM refresh_runs WHERE provider=? AND status='succès' GROUP BY substr(started_at,1,10)) GROUP BY day,q.direction ORDER BY day DESC LIMIT 60",(ferryhopper_quotes.PROVIDER,ferryhopper_quotes.PROVIDER))]
            return self.json({'last_attempt':dict(attempt) if attempt else None,'last_success':dict(last) if last else None,'current':current,'history':history})
        if urlparse(self.path).path=='/api/corsica-ferries':
            with db() as c:
                last=c.execute('SELECT * FROM fh_runs ORDER BY id DESC LIMIT 1').fetchone()
                good=c.execute("SELECT * FROM fh_runs WHERE status='succès' ORDER BY id DESC LIMIT 1").fetchone()
                rows=[dict(x) for x in c.execute('SELECT * FROM fh_sailings WHERE run_id=? ORDER BY departure_date,departure_time',(good['id'],))] if good else []
            return self.json({'last_attempt':dict(last) if last else None,'last_success':dict(good) if good else None,'sailings':rows,'source':ferryhopper.SOURCE,'notice':'Horaires indicatifs uniquement : aucun prix familial, aucune cabine pour quatre ni dimension de véhicule ne sont confirmés.'})
        if urlparse(self.path).path=='/api/linea-indicatif':
            with db() as c:
                last=c.execute('SELECT * FROM linea_runs ORDER BY id DESC LIMIT 1').fetchone()
                good=c.execute("SELECT * FROM linea_runs WHERE status='succès' ORDER BY id DESC LIMIT 1").fetchone()
                data=[dict(x) for x in c.execute('''SELECT o.*, (SELECT o2.price FROM linea_offers o2 JOIN linea_runs r2 ON r2.id=o2.run_id WHERE o2.pkg_key=o.pkg_key AND o2.run_id<o.run_id AND r2.status='succès' ORDER BY o2.run_id DESC LIMIT 1) as previous_price FROM linea_offers o WHERE o.run_id=? ORDER BY o.departure''',(good['id'],))] if good else []
            return self.json({'last_attempt':dict(last) if last else None,'last_success':dict(good) if good else None,'offers':data,'source':corsica_linea.SOURCE,'notice':'Prix indicatifs de recherche ; cabine et dimensions exactes du véhicule non confirmées.'})
        if urlparse(self.path).path=='/api/sailings':
            with db() as c:
                items=[dict(r) for r in c.execute('SELECT * FROM sailings ORDER BY departure_date,departure_time')]
                status=[dict(r) for r in c.execute('SELECT * FROM sailing_status ORDER BY company')]
            return self.json({'sailings':items,'sources':status})
        if urlparse(self.path).path=='/api/status':
            with db() as c:
                row=c.execute('SELECT * FROM refresh_runs WHERE '+ADAPTER_WHERE+' ORDER BY id DESC LIMIT 1',adapter_args()).fetchone()
                last=c.execute("SELECT * FROM refresh_runs WHERE status='succès' AND "+ADAPTER_WHERE+" ORDER BY id DESC LIMIT 1",adapter_args()).fetchone()
                snapshots=c.execute('SELECT count(*) AS n FROM quotes q JOIN refresh_runs r ON r.id=q.refresh_id WHERE '+ADAPTER_WHERE.replace('provider','r.provider'),adapter_args()).fetchone()['n']
            configured=bool(os.getenv('CORSICA_ADAPTER','').strip())
            return self.json({'configured':configured,'last_run':dict(row) if row else None,'last_success':dict(last) if last else None,'stored_snapshots':snapshots})
        return super().do_GET()
    def do_POST(self):
        if self.path!='/api/quotes': return self.json({'error':'Introuvable'},404)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if n>10000: raise ValueError('Données trop volumineuses')
            x=json.loads(self.rfile.read(n)); direction=x['direction']; kind=x['kind']; port=x['port']; dep=x['departure_date']; t=x['departure_time']; price=float(x['price']); source=x['source'].strip(); company=x['company'].strip(); notes=x.get('notes','').strip(); rd=x.get('return_date',''); rt=x.get('return_time',''); rp=x.get('return_port','')
            if direction not in ('aller','retour','ar') or port not in ('Marseille','Savone') or kind not in ('voyage','reference'): raise ValueError('Choix invalide')
            d=date.fromisoformat(dep)
            if not re.fullmatch(r'\d{2}:\d{2}',t): raise ValueError('Horaire invalide')
            datetime.strptime(t,'%H:%M')
            if direction=='ar':
                r=date.fromisoformat(rd)
                if r<=d or rp not in ('Marseille','Savone') or not re.fullmatch(r'\d{2}:\d{2}',rt): raise ValueError('Retour invalide')
                datetime.strptime(rt,'%H:%M')
            else: rd=rt=rp=''
            if kind=='reference' and (d.month not in (6,7,8,9) or (rd and date.fromisoformat(rd).month not in (6,7,8,9))): raise ValueError('La référence doit concerner une traversée de juin à septembre.')
            if not (0 < price < 100000): raise ValueError('Prix invalide')
            u=urlparse(source)
            if u.scheme not in ('http','https') or not u.netloc: raise ValueError('Ajoutez une URL source valide')
            if not company or len(company)>100 or len(source)>1000 or len(notes)>500: raise ValueError('Champs invalides')
            with db() as c:
                c.execute('INSERT INTO quotes (direction,port,company,departure_date,departure_time,price,accommodation,source,notes,checked_at,kind,return_date,return_time,return_port) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(direction,port,company,dep,t,price,'Cabine',source,notes,datetime.now().astimezone().isoformat(timespec='minutes'),kind,rd,rt,rp))
            return self.json({'ok':True},201)
        except (ValueError,TypeError,KeyError,json.JSONDecodeError) as e: return self.json({'error':str(e)},400)
    def do_DELETE(self):
        m=re.fullmatch(r'/api/quotes/(\d+)',self.path)
        if not m: return self.json({'error':'Introuvable'},404)
        with db() as c:
            row=c.execute('SELECT refresh_id FROM quotes WHERE id=?',(int(m.group(1)),)).fetchone()
            if not row: return self.json({'error':'Relevé introuvable'},404)
            if row['refresh_id'] is not None: return self.json({'error':'Les observations automatiques sont conservées pour préserver leur historique.'},403)
            c.execute('DELETE FROM quotes WHERE id=?',(int(m.group(1)),))
        return self.json({'ok':True})
if __name__=='__main__':
    threading.Thread(target=scheduler,daemon=True).start(); threading.Thread(target=schedule_scheduler,daemon=True).start(); threading.Thread(target=linea_scheduler,daemon=True).start(); threading.Thread(target=fh_scheduler,daemon=True).start(); threading.Thread(target=fh_quote_scheduler,daemon=True).start(); threading.Thread(target=linea_auto_scheduler,daemon=True).start(); threading.Thread(target=mcp_scheduler,daemon=True).start(); host=os.getenv('CORSICA_HOST','127.0.0.1'); print(f'Corsica Market sur http://{host}:8000',flush=True); ThreadingHTTPServer((host,8000),Handler).serve_forever()
