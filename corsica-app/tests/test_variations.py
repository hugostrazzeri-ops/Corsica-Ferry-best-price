import json, os, shutil, sqlite3, tempfile, threading, unittest, urllib.request
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
import server

class VariationTests(unittest.TestCase):
 def test_previous_comparable_offer_and_threshold(self):
  with tempfile.TemporaryDirectory() as t:
   target=Path(t)/'test.sqlite'; shutil.copy2(server.DB,target)
   with closing(sqlite3.connect(target)) as c, c:
    c.execute('DELETE FROM quotes'); c.execute('DELETE FROM refresh_runs')
    old=c.execute("INSERT INTO refresh_runs(started_at,finished_at,status,provider,count) VALUES('2026-01-01','2026-01-01','succès',?,1)",(server.ferryhopper_quotes.PROVIDER,)).lastrowid
    new=c.execute("INSERT INTO refresh_runs(started_at,finished_at,status,provider,count) VALUES('2026-01-02','2026-01-02','succès',?,1)",(server.ferryhopper_quotes.PROVIDER,)).lastrowid
    for rid,price in [(old,300),(new,250)]:
     c.execute("INSERT INTO quotes(direction,port,company,departure_date,departure_time,price,accommodation,source,notes,checked_at,kind,refresh_id,offer_key) VALUES('aller','Savone','test','2027-07-19','08:30',?,'Cabine','https://example.com','','2026-01-01','voyage',?,'same-trip-HO4')",(price,rid))
   with patch.object(server,'DB',str(target)), patch.dict(os.environ,{'CORSICA_ALERT_EUR':'275'}):
    http=ThreadingHTTPServer(('127.0.0.1',0),server.Handler); worker=threading.Thread(target=http.serve_forever,daemon=True);worker.start()
    try:
     with urllib.request.urlopen('http://127.0.0.1:'+str(http.server_port)+'/api/variations') as resp: data=json.load(resp)
     self.assertEqual(len(data['offers']),1); row=data['offers'][0]
     self.assertEqual((row['price'],row['previous_price'],row['delta']),(250,300,-50));self.assertTrue(row['under_threshold'])
    finally: http.shutdown();http.server_close();worker.join()
if __name__=='__main__':unittest.main()
