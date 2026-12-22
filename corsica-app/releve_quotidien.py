#!/usr/bin/env python3
"""Relevé quotidien sans serveur (GitHub Actions ou terminal).

Lance les deux collecteurs de devis complets (Corsica Ferries via Ferryhopper,
Corsica Linea suivi automatique), puis régénère l'historique publié dans
../historique. Chaque source n'est relancée que si sa dernière tentative date
de plus de MIN_HOURS heures, pour éviter les doubles relevés (et les dossiers
provisoires Corsica Linea en double). `--forcer` ignore ce garde-fou.
"""
import os, sqlite3, sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import daily_update, ferryhopper_quotes, linea_auto, export_historique, export_dashboard

DB = ROOT / 'tarifs.sqlite3'
MIN_HOURS = 4  # deux relevés par jour ; GitHub retarde souvent les lancements de plusieurs heures


def last_attempt(provider):
    with sqlite3.connect(DB, timeout=30) as c:
        row = c.execute('SELECT started_at FROM refresh_runs WHERE provider=? ORDER BY id DESC LIMIT 1', (provider,)).fetchone()
    if not row:
        return None
    try:
        ts = datetime.fromisoformat(row[0])
        return ts if ts.tzinfo else ts.astimezone()
    except ValueError:
        return None


def due(provider, force):
    if force:
        return True
    last = last_attempt(provider)
    return last is None or datetime.now().astimezone() - last >= timedelta(hours=MIN_HOURS)


def main():
    force = '--forcer' in sys.argv[1:]
    with sqlite3.connect(DB, timeout=30) as c:
        c.row_factory = sqlite3.Row
        daily_update.init(c)
        linea_auto.init(c)

    if due(ferryhopper_quotes.PROVIDER, force):
        ferryhopper_quotes.sync()
    else:
        print('Corsica Ferries : relevé déjà effectué il y a moins de', MIN_HOURS, 'h', flush=True)

    if os.getenv('CORSICA_LINEA_AUTO', '1') == '0':
        print('Corsica Linea : désactivé (CORSICA_LINEA_AUTO=0)', flush=True)
    elif due(linea_auto.PROVIDER, force):
        linea_auto.sync()
    else:
        print('Corsica Linea : relevé déjà effectué il y a moins de', MIN_HOURS, 'h', flush=True)

    export_historique.main()
    export_dashboard.main()


if __name__ == '__main__':
    main()
