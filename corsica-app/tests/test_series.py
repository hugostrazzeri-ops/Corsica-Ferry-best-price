import json, shutil, sqlite3, tempfile, threading, unittest, urllib.request
from contextlib import closing
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
import server

class SeriesTests(unittest.TestCase):
 def test_due(self):
  now=datetime(2026,12,2,12,0,tzinfo=timezone.utc)
  self.assertTrue(server.quote_due(None,now,6))
  self.assertTrue(server.quote_due('2026-12-02T05:59:00+00:00',now,6))
  self.assertFalse(server.quote_due('2026-12-02T06:01:00+00:00',now,6))
  self.assertTrue(server.quote_due('bad-date',now,6))
 def test_series_preserves_failed_and_missing_runs(self):
  with tempfile.TemporaryDirectory() as t:
   db=Path(t)/'test.sqlite';shutil.copy2(server.DB,db)
   with closing(sqlite3.connect(db)) as c,c:
    c.execute('DELETE FROM quotes'); c.execute('DELETE FROM refresh_runs');provider=server.ferryhopper_quotes.PROVIDER
    ids=[]
    for day,status in [('01','succès'),('02','échec'),('03','succès'),('04','succès')]:
     ids.append(c.execute('INSERT INTO refresh_runs(started_at,finished_at,status,provider) VALUES(?,?,?,?)',('2026-12-'+day+'T10:00:00+00:00','2026-12-'+day+'T10:02:00+00:00',status,provider)).lastrowid)
    for run,price in [(ids[0],300),(ids[3],250)]:
     c.execute("INSERT INTO quotes(direction,port,company,departure_date,departure_time,price,accommodation,source,notes,checked_at,kind,refresh_id,offer_key) VALUES('aller','Savone','test','2027-07-19','08:30',?,'Cabine','https://example.com','','2026-12-01T10:01:00+00:00','voyage',?,'same')",(price,run))
   with patch.object(server,'DB',str(db)):
    http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler);thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
    try:
     base='http://127.0.0.1:'+str(http.server_port)
     with urllib.request.urlopen(base+'/api/series?key=same') as r:d=json.load(r)
     self.assertEqual([p['price'] for p in d['points']],[300,None,None,250]);self.assertEqual(d['points'][1]['status'],'échec')
     with urllib.request.urlopen(base+'/api/series-offres') as r:lst=json.load(r)
     self.assertEqual(len(lst['offers']),1);self.assertTrue(lst['offers'][0]['seen_in_latest_success'])
    finally:http.shutdown();http.server_close();thread.join()
if __name__=='__main__':unittest.main()
