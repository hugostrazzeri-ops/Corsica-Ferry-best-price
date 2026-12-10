"""Official Ferryhopper MCP discovery, read-only. Never a family quote."""
import json, sqlite3, time, urllib.request
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

DB = Path(__file__).resolve().parent / 'tarifs.sqlite3'
URL = 'https://mcp.ferryhopper.com/mcp'
DOC = 'https://ferryhopper.github.io/fh-mcp/'

def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')

def init(c):
    c.execute('''CREATE TABLE IF NOT EXISTS mcp_runs(id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, message TEXT NOT NULL DEFAULT '', count INTEGER NOT NULL DEFAULT 0)''')
    c.execute('''CREATE TABLE IF NOT EXISTS mcp_sailings(run_id INTEGER NOT NULL, direction TEXT NOT NULL, continental_port TEXT NOT NULL, travel_date TEXT NOT NULL, trip_id TEXT NOT NULL, departure TEXT NOT NULL, arrival TEXT NOT NULL, company TEXT NOT NULL, vessel TEXT NOT NULL, cabin INTEGER, vehicle INTEGER, PRIMARY KEY(run_id, direction, continental_port, travel_date, trip_id))''')

def rpc(method, params, req_id):
    body = json.dumps({'jsonrpc':'2.0','id':req_id,'method':method,'params':params}).encode()
    req = urllib.request.Request(URL, data=body, method='POST', headers={'Accept':'application/json, text/event-stream', 'Content-Type':'application/json', 'MCP-Protocol-Version':'2025-03-26', 'User-Agent':'CorsicaMarket/1.0 (personal read-only research)'})
    with urllib.request.urlopen(req,timeout=30) as response:
        data=response.read(2_000_001)
        if len(data)>2_000_000: raise ValueError('Réponse MCP trop volumineuse')
        text=data.decode('utf-8')
        if 'text/event-stream' in response.headers.get('Content-Type',''):
            entries=[line[5:].strip() for line in text.splitlines() if line.startswith('data:')]
            if not entries: raise ValueError('Réponse MCP vide')
            result=json.loads(entries[-1])
        else: result=json.loads(text)
    if result.get('id')!=req_id or 'error' in result or not isinstance(result.get('result'),dict): raise ValueError('Erreur protocole MCP')
    return result['result']

def sync():
    with closing(sqlite3.connect(DB, timeout=30)) as c, c:
        init(c)
        run=c.execute('INSERT INTO mcp_runs(started_at,status) VALUES (?,?)',(now(),'en cours')).lastrowid
    try:
        rpc('initialize',{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'Corsica Market','version':'1.0'}},1)
        records=[]
        for direction, center in [('aller',date(2027,7,19)),('retour',date(2027,8,7))]:
            for port in ('Marseille','Savona'):
                for delta in range(-2,3):
                    day=(center+timedelta(days=delta)).isoformat()
                    origin, dest=(port,'Bastia') if direction=='aller' else ('Bastia',port)
                    response=rpc('tools/call',{'name':'search_ferry_trips','arguments':{'legs':[{'departureLocation':origin,'arrivalLocation':dest,'departureDate':day}]}},2)
                    if response.get('isError'): raise ValueError('Recherche MCP refusée')
                    data=response.get('structuredContent'); legs=data.get('legs') if isinstance(data,dict) else None
                    if not isinstance(legs,list) or len(legs)!=1 or not isinstance(legs[0].get('options'),list) or legs[0].get('departureDate')!=day: raise ValueError('Recherche MCP incomplète')
                    leg=legs[0]
                    expected=('MRS' if port=='Marseille' else 'SVN','BIA') if direction=='aller' else ('BIA','MRS' if port=='Marseille' else 'SVN')
                    if (leg.get('departurePort',{}).get('code'),leg.get('arrivalPort',{}).get('code'))!=expected: raise ValueError('Ports MCP inattendus')
                    for option in leg['options']:
                        segments=option.get('segments',[])
                        if len(segments)!=1: continue
                        s=segments[0]; tid=option.get('id'); dep=s.get('departureDateTime'); arr=s.get('arrivalDateTime')
                        if not isinstance(tid,str) or not tid or not isinstance(dep,str) or not isinstance(arr,str): raise ValueError('Traversée MCP invalide')
                        datetime.fromisoformat(dep.replace('Z','+00:00')); datetime.fromisoformat(arr.replace('Z','+00:00'))
                        if dep[:10]!=day or (s.get('departurePort',{}).get('code'),s.get('arrivalPort',{}).get('code'))!=expected: raise ValueError('Itinéraire MCP incohérent')
                        flags=[s.get('hasCabin'),s.get('hasVehicles')]
                        if any(x is not None and not isinstance(x,bool) for x in flags): raise ValueError('Indicateur MCP invalide')
                        records.append((run,direction,'Savone' if port=='Savona' else port,day,tid,dep,arr,str(s.get('ownerCompany',{}).get('name','')),str(s.get('vessel',{}).get('name','')),*(None if x is None else int(x) for x in flags)))
                    time.sleep(.3)
        with closing(sqlite3.connect(DB,timeout=30)) as c, c:
            c.executemany('INSERT INTO mcp_sailings VALUES (?,?,?,?,?,?,?,?,?,?,?)',records)
            c.execute('UPDATE mcp_runs SET finished_at=?,status=?,message=?,count=? WHERE id=?',(now(),'succès',f'20 recherches, {len(records)} traversées directes',len(records),run))
        print('Ferryhopper MCP :',len(records),'traversées directes',flush=True)
        return True
    except Exception as exc:
        with closing(sqlite3.connect(DB,timeout=30)) as c, c:
            c.execute('UPDATE mcp_runs SET finished_at=?,status=?,message=? WHERE id=?',(now(),'échec','Recherche incomplète ou source indisponible : dernière réussite conservée.',run))
        print('Ferryhopper MCP : échec',type(exc).__name__,str(exc)[:160],flush=True)
        return False

if __name__=='__main__':
    raise SystemExit(0 if sync() else 1)
