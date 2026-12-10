import sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import daily_update, linea_devis as d

def sample():
 return {'currencyKey':'EUR','invoice':{'grandTotal':305.97},'outwardVoyage':{'pkgKey':d.PKG,'departureDateTime':'2027-07-19T18:00:00','portFrom':'MARSEILLE','portTo':'BASTIA',
  'passengers':[{'ageCategory':x,'hasInstallation':True,'installationSeqN':1} for x in ('ADULT','ADULT','CHILD','CHILD')],
  'vehicles':[{'priceCategory':'CAR','maker':'SEAT','model':'ARONA','fuelType':'ESSENCE','dimension':{'height':1.99,'length':4.14,'width':1.78}}],
  'installations':[{'seqN':1,'code':'A4I','type':'CABINE','capacity':4,'occupancy':4}]}}

class DevisTest(unittest.TestCase):
 def test_validator_rejects_wrong_inputs(self):
  self.assertEqual(d.validate(sample()),305.97)
  a=sample();a['outwardVoyage']['vehicles'][0]['dimension']['height']=1.55
  with self.assertRaises(ValueError):d.validate(a)
  a=sample();a['outwardVoyage']['passengers'][3]['installationSeqN']=2
  with self.assertRaises(ValueError):d.validate(a)
  a=sample();a['currencyKey']='USD'
  with self.assertRaises(ValueError):d.validate(a)
 def test_return_validation(self):
  a=sample();v=a['outwardVoyage'];v.update(pkgKey=d.TRIPS['retour']['pkg'],departureDateTime='2027-08-07T18:00:00',portFrom='BASTIA',portTo='MARSEILLE');a['invoice']['grandTotal']=558.54
  self.assertEqual(d.validate(a),558.54)
  self.assertEqual(d.trip_for(a)[0],'retour')
  v['portTo']='AJACCIO'
  with self.assertRaises(ValueError):d.validate(a)
 def test_record_once_and_validation_before_write(self):
  with tempfile.TemporaryDirectory() as t:
   target=Path(t)/'data.sqlite'
   with closing(sqlite3.connect(target)) as c, c:
    c.row_factory=sqlite3.Row
    c.execute('''CREATE TABLE quotes (id INTEGER PRIMARY KEY, direction TEXT, port TEXT, company TEXT, departure_date TEXT, departure_time TEXT, price REAL, accommodation TEXT, source TEXT, notes TEXT, checked_at TEXT, kind TEXT, return_date TEXT, return_time TEXT, return_port TEXT, refresh_id INTEGER, offer_key TEXT)''');daily_update.init(c)
   with patch.object(d,'DB',target):
    self.assertEqual(d.save(sample(),'2026-12-01T21:00:00+01:00'),305.97)
    bad=sample();bad['outwardVoyage']['vehicles'][0]['fuelType']='DIESEL'
    with self.assertRaises(ValueError):d.save(bad)
   with closing(sqlite3.connect(target)) as c:
    self.assertEqual(c.execute('SELECT count(*) FROM quotes').fetchone()[0],1)
    self.assertEqual(c.execute('SELECT count(*) FROM refresh_runs').fetchone()[0],1)
if __name__=='__main__': unittest.main()
