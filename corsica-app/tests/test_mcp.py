import sqlite3, tempfile, unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import ferryhopper_mcp as m

class MCPTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/'test.sqlite'; self.original=m.DB; m.DB=self.path
 def tearDown(self): m.DB=self.original; self.tmp.cleanup()
 def response(self,method,params,ident):
  if method=='initialize':return {'protocolVersion':'2025-03-26'}
  x=params['arguments']['legs'][0]; codes={'Savona':'SVN','Marseille':'MRS','Bastia':'BIA'}; orig=codes[x['departureLocation']]; dest=codes[x['arrivalLocation']]
  options=[]
  if orig=='SVN':
   options=[{'id':'trip-'+x['departureDate'],'segments':[{'departurePort':{'code':orig},'arrivalPort':{'code':dest},'departureDateTime':x['departureDate']+'T08:30:00Z','arrivalDateTime':x['departureDate']+'T16:00:00Z','ownerCompany':{'name':'Corsica Ferries'},'vessel':{'name':'Vessel'},'hasCabin':True,'hasVehicles':True}]}]
  return {'structuredContent':{'legs':[{'departureDate':x['departureDate'],'departurePort':{'code':orig},'arrivalPort':{'code':dest},'options':options}]}}
 def test_success_then_failure_retains_history(self):
  with patch.object(m,'rpc',side_effect=self.response),patch.object(m.time,'sleep'): self.assertTrue(m.sync())
  with closing(sqlite3.connect(self.path)) as c:
   self.assertEqual(c.execute('select count(*) from mcp_sailings').fetchone()[0],5)
  calls=[0]
  def failing(*args):
   calls[0]+=1
   if calls[0]==5: raise ValueError('failed')
   return self.response(*args)
  with patch.object(m,'rpc',side_effect=failing),patch.object(m.time,'sleep'): self.assertFalse(m.sync())
  with closing(sqlite3.connect(self.path)) as c:
   self.assertEqual(c.execute('select status from mcp_runs order by id').fetchall(),[('succès',),('échec',)])
   self.assertEqual(c.execute('select count(*) from mcp_sailings').fetchone()[0],5)
 def test_rejects_malformed_source(self):
  def malformed(method,params,ident):
   return {} if method=='initialize' else {'structuredContent':{}}
  with patch.object(m,'rpc',side_effect=malformed),patch.object(m.time,'sleep'): self.assertFalse(m.sync())
  with closing(sqlite3.connect(self.path)) as c:self.assertEqual(c.execute('select count(*) from mcp_sailings').fetchone()[0],0)
if __name__=='__main__':unittest.main()
