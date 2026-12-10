import os, sqlite3, tempfile, unittest
from contextlib import closing
from pathlib import Path
import linea_auto, server


class AdapterFilterTest(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:'); self.c.row_factory = sqlite3.Row
        self.c.execute("CREATE TABLE refresh_runs (id INTEGER PRIMARY KEY, started_at TEXT, status TEXT, provider TEXT)")

    def last(self):
        return self.c.execute('SELECT * FROM refresh_runs WHERE ' + server.ADAPTER_WHERE + ' ORDER BY id DESC LIMIT 1', server.adapter_args()).fetchone()

    def test_internal_collectors_ignored(self):
        self.c.executemany('INSERT INTO refresh_runs(started_at,status,provider) VALUES(?,?,?)', [
            ('2026-12-01', 'succès', 'MonAdaptateur'),
            ('2026-12-02', 'succès', server.ferryhopper_quotes.PROVIDER),
            ('2026-12-02', 'succès', server.linea_auto.PROVIDER),
            ('2026-12-02', 'succès', 'Corsica Linea / simulation ponctuelle retour')])
        self.assertEqual(self.last()['provider'], 'MonAdaptateur')

    def test_adapter_run_in_progress_counts(self):
        self.c.execute("INSERT INTO refresh_runs(started_at,status,provider) VALUES('2026-12-02','en cours','')")
        self.assertEqual(self.last()['status'], 'en cours')


class ResetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.old = linea_auto.DB
        linea_auto.DB = Path(self.tmp.name) / 't.sqlite3'
        with closing(linea_auto.connection()) as c, c: linea_auto.init(c)

    def tearDown(self):
        linea_auto.DB = self.old; self.tmp.cleanup()

    def state(self):
        with closing(linea_auto.connection()) as c: return dict(c.execute('SELECT * FROM linea_auto_state').fetchone())

    def test_refuses_when_active(self):
        linea_auto.state_update(active=1, paused=1, unsafe=1)
        with self.assertRaises(RuntimeError): linea_auto.reset()
        self.assertEqual(self.state()['paused'], 1)

    def test_force_clears_active(self):
        linea_auto.state_update(active=1, paused=1, unsafe=1)
        linea_auto.reset(force=True)
        s = self.state(); self.assertEqual((s['active'], s['paused'], s['unsafe']), (0, 0, 0))

    def test_plain_reset_when_paused(self):
        linea_auto.state_update(paused=1, unsafe=1)
        linea_auto.reset()
        self.assertEqual(self.state()['paused'], 0)


class HostTest(unittest.TestCase):
    def test_default_is_local(self):
        src = Path(server.__file__).read_text(encoding='utf-8')
        self.assertIn("os.getenv('CORSICA_HOST','127.0.0.1')", src)
        self.assertNotIn("('0.0.0.0',8000)", src)


if __name__ == '__main__':
    unittest.main()
