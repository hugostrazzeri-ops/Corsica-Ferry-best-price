import sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch
import daily_update, linea_auto as a
from test_linea_devis import sample

class AutoTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.db=Path(self.tmp.name)/'test.sqlite';self.patch=patch.object(a,'DB',self.db);self.patch.start()
  with closing(sqlite3.connect(self.db)) as c,c:
   c.row_factory=sqlite3.Row
   c.execute('''CREATE TABLE quotes (id INTEGER PRIMARY KEY,direction TEXT,port TEXT,company TEXT,departure_date TEXT,departure_time TEXT,price REAL,accommodation TEXT,source TEXT,notes TEXT,checked_at TEXT,kind TEXT,return_date TEXT,return_time TEXT,return_port TEXT,refresh_id INTEGER,offer_key TEXT)''')
   daily_update.init(c);a.init(c)
 def tearDown(self):self.patch.stop();self.tmp.cleanup()
 def task(self):return {'direction':'aller','date':'2027-07-19','time':'18:00','pkg':a_value_pkg(),'shipcode':'GOTA','from':'MARSEILLE','to':'BASTIA'}
 def test_validate_requires_all_passengers_vehicle_cabin(self):
  value=sample(); t=self.task();self.assertEqual(a.verify(value,t,'A4I'),305.97)
  value['outwardVoyage']['vehicles'][0]['dimension']['height']=1.55
  with self.assertRaises(ValueError):a.verify(value,t,'A4I')
 def test_only_one_batch_and_paused_state(self):
  self.assertIsNotNone(a.begin()); self.assertIsNone(a.begin())
  a.state_update(active=0,paused=1)
  self.assertIsNone(a.begin())
 def test_failure_does_not_save_partial_and_stops_on_unsafe(self):
  manager=MagicMock();manager.__enter__.return_value.chromium.launch.return_value=MagicMock()
  def fake_quote(*_):
   a.state_update(unsafe=1,paused=1)
   raise RuntimeError('déverrouillage inconnu')
  with patch('playwright.sync_api.sync_playwright',return_value=manager),patch.object(a,'tasks',return_value=[self.task()]),patch.object(a,'quote',side_effect=fake_quote):
   self.assertFalse(a.sync())
  with closing(sqlite3.connect(self.db)) as c:
   self.assertEqual(c.execute('select count(*) from quotes').fetchone()[0],0)
   self.assertEqual(c.execute('select active,paused,unsafe from linea_auto_state').fetchone(),(0,1,1))
   self.assertEqual(c.execute('select status from refresh_runs').fetchone()[0],'échec')
 def test_successful_batch_archives_atomically(self):
  manager=MagicMock();manager.__enter__.return_value.chromium.launch.return_value=MagicMock()
  observation={'price':305.97,'code':'A4I','cabin_description':'4 lits','checked_at':'2026-12-01T23:00:00+01:00'}
  with patch('playwright.sync_api.sync_playwright',return_value=manager),patch.object(a,'tasks',return_value=[self.task()]),patch.object(a,'quote',return_value=observation),patch.object(a.time,'sleep'):
   self.assertTrue(a.sync())
  with closing(sqlite3.connect(self.db)) as c:
   self.assertEqual(c.execute('select price,offer_key from quotes').fetchone(),(305.97,'aller:20270719:18:00:GOTA:A4I'))
   self.assertEqual(c.execute('select status,count from refresh_runs').fetchone(),('succès',1))
   self.assertEqual(c.execute('select active,paused,unsafe from linea_auto_state').fetchone(),(0,0,0))

def a_value_pkg():return 'GOTA270719MRS-BIA / NUIT'
if __name__=='__main__':unittest.main()
