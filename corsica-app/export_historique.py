#!/usr/bin/env python3
"""Exporte l'historique des devis complets vers ../historique (CSV, graphique, README)."""
import csv, sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import ferryhopper_quotes, linea_auto, fenetres

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'tarifs.sqlite3'
OUT = ROOT.parent / 'historique'
TZ = ZoneInfo('Europe/Zurich')
PROVIDERS = {ferryhopper_quotes.PROVIDER: 'Corsica Ferries', linea_auto.PROVIDER: 'Corsica Linea'}
JOURS = ['lun', 'mar', 'mer', 'jeu', 'ven', 'sam', 'dim']
SENS = {'aller': 'Aller (16–22 juil.)', 'retour': 'Retour (3–7 août)'}


def local(ts):
    d = datetime.fromisoformat(ts)
    if d.tzinfo is None:
        d = d.replace(tzinfo=ZoneInfo('UTC'))
    return d.astimezone(TZ)


def eur(v):
    return f"{v:,.2f} €".replace(',', ' ').replace('.', ',')


def delta(new, old):
    if old is None:
        return '—'
    d = new - old
    if abs(d) < 0.005:
        return '='
    return ('▼ ' if d < 0 else '▲ ') + eur(abs(d))


def load():
    with sqlite3.connect(DB) as c:
        c.row_factory = sqlite3.Row
        runs = [dict(r) for r in c.execute(
            f"SELECT * FROM refresh_runs WHERE provider IN ({','.join('?' * len(PROVIDERS))}) ORDER BY id",
            tuple(PROVIDERS))]
        quotes = [dict(r) for r in c.execute(
            "SELECT q.*, r.started_at AS run_started, r.provider AS run_provider FROM quotes q "
            "JOIN refresh_runs r ON r.id = q.refresh_id WHERE r.status = 'succès' "
            f"AND r.provider IN ({','.join('?' * len(PROVIDERS))}) ORDER BY q.id",
            tuple(PROVIDERS))]
    return runs, quotes


def main():
    OUT.mkdir(exist_ok=True)
    runs, quotes = load()

    # Dernier cycle réussi de chaque jour, par compagnie
    last_run_of_day = {}
    for q in quotes:
        day = local(q['run_started']).date().isoformat()
        k = (day, PROVIDERS[q['run_provider']])
        last_run_of_day[k] = max(last_run_of_day.get(k, 0), q['refresh_id'])
    rows = []
    for q in quotes:
        day = local(q['run_started']).date().isoformat()
        comp = PROVIDERS[q['run_provider']]
        if last_run_of_day[(day, comp)] != q['refresh_id'] or not fenetres.dans_fenetre(q['direction'], q['departure_date']):
            continue
        cabine = q['offer_key'].rsplit(':', 1)[-1] if q['offer_key'] else ''
        rows.append({'jour_releve': day, 'compagnie': comp, 'sens': q['direction'], 'port': q['port'],
                     'date_depart': q['departure_date'], 'heure': q['departure_time'], 'cabine': cabine,
                     'prix_eur': round(q['price'], 2), 'offre': q['offer_key']})

    with open(OUT / 'prix.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ['jour_releve'])
        w.writeheader(); w.writerows(rows)

    # Minimum par jour × compagnie × sens
    mins = defaultdict(lambda: None)
    counts = defaultdict(int)
    for r in rows:
        k = (r['jour_releve'], r['compagnie'], r['sens'])
        counts[k] += 1
        if mins[k] is None or r['prix_eur'] < mins[k]['prix_eur']:
            mins[k] = r
    days = sorted({k[0] for k in mins})
    with open(OUT / 'minimums.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['jour_releve', 'compagnie', 'sens', 'prix_min_eur', 'date_depart', 'heure', 'nb_offres'])
        for k in sorted(mins):
            m = mins[k]
            w.writerow([*k, m['prix_eur'], m['date_depart'], m['heure'], counts[k]])

    def best(day, sens):
        cands = [mins[(day, c, sens)] for c in PROVIDERS.values() if mins.get((day, c, sens))]
        return min(cands, key=lambda r: r['prix_eur']) if cands else None

    combo = {}
    for d in days:
        a, r = best(d, 'aller'), best(d, 'retour')
        if a and r:
            combo[d] = (a, r, a['prix_eur'] + r['prix_eur'])

    chart(days, mins, combo)
    readme(runs, rows, days, mins, combo, best)
    print('Historique exporté :', len(rows), 'observations,', len(days), 'jour(s)', flush=True)


def chart(days, mins, combo):
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
    except ImportError:
        print('matplotlib absent : graphique non généré', flush=True)
        return
    if not days:
        return
    x = [datetime.fromisoformat(d) for d in days]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 7.5), sharex=True, gridspec_kw={'height_ratios': [1, 1.3]})
    colors = {'Corsica Ferries': '#2a6fdb', 'Corsica Linea': '#e0752d'}
    for comp, col in colors.items():
        for sens, ls in (('aller', '-'), ('retour', '--')):
            ys = [mins[(d, comp, sens)]['prix_eur'] if mins.get((d, comp, sens)) else None for d in days]
            pts = [(xi, y) for xi, y in zip(x, ys) if y is not None]
            if pts:
                ax2.plot(*zip(*pts), ls, marker='o', ms=4, color=col, label=f'{comp} · {sens}')
    cx = [datetime.fromisoformat(d) for d in combo]
    if cx:
        ax1.plot(cx, [v[2] for v in combo.values()], '-o', ms=5, color='#1b8a5a')
        last = list(combo.values())[-1][2]
        ax1.annotate(eur(last), (cx[-1], last), textcoords='offset points', xytext=(6, 6), fontsize=10, color='#1b8a5a')
    ax1.set_title('Meilleur aller + retour (cabine 4 lits, voiture, 2 adultes + 2 enfants)', fontsize=11, loc='left')
    ax2.set_title('Prix minimum par compagnie et par sens', fontsize=11, loc='left')
    for ax in (ax1, ax2):
        ax.grid(alpha=.25); ax.spines[['top', 'right']].set_visible(False)
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f'{v:,.0f} €'.replace(',', ' ')))
    ax2.legend(fontsize=9, frameon=False, ncol=2)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter('%d.%m'))
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(OUT / 'evolution.png', dpi=130)
    plt.close(fig)


def readme(runs, rows, days, mins, combo, best):
    L = ['# Suivi quotidien des prix Corsica', '',
         'Généré automatiquement chaque matin par GitHub Actions. Devis indicatifs complets : '
         '2 adultes + 2 enfants (6 et 4 ans), SEAT Arona avec coffre, cabine 4 lits sur chaque trajet. '
         'À confirmer sur le site du vendeur avant achat.', '']
    L += ['## Derniers relevés', '', '| Source | Dernière tentative | Statut | Offres |', '|---|---|---|---|']
    for prov, name in PROVIDERS.items():
        r = next((r for r in reversed(runs) if r['provider'] == prov), None)
        if r:
            L.append(f"| {name} | {local(r['started_at']):%d.%m.%Y %H:%M} | {r['status']} | {r['count']} |")
    L.append('')
    if not days:
        L += ['Aucun relevé réussi pour l’instant.']
    else:
        today = days[-1]; prev = days[-2] if len(days) > 1 else None
        L += [f'## Meilleurs prix au {datetime.fromisoformat(today):%d.%m.%Y}', '',
              '| | Prix | Traversée | Variation vs relevé précédent |', '|---|---|---|---|']
        for sens, label in SENS.items():
            b = best(today, sens)
            if b:
                p = best(prev, sens) if prev else None
                L.append(f"| {label} | **{eur(b['prix_eur'])}** | {b['compagnie']}, {b['port']}, "
                         f"{datetime.fromisoformat(b['date_depart']):%d.%m} à {b['heure']} ({b['cabine']}) | "
                         f"{delta(b['prix_eur'], p['prix_eur'] if p else None)} |")
        if today in combo:
            old = combo.get(prev, (None, None, None))[2] if prev else None
            L.append(f"| **Aller + retour** | **{eur(combo[today][2])}** | combinaison des deux meilleurs | {delta(combo[today][2], old)} |")
        L += ['', '![Évolution des prix](evolution.png)', '']
        L += ['## Minimum par jour de relevé', '',
              '| Relevé | Ferries aller | Ferries retour | Linea aller | Linea retour | Meilleur A+R |', '|---|---|---|---|---|---|']
        for d in reversed(days[-90:]):
            cell = lambda c, s: eur(mins[(d, c, s)]['prix_eur']) if mins.get((d, c, s)) else '—'
            L.append(f"| {datetime.fromisoformat(d):%d.%m.%Y} | {cell('Corsica Ferries','aller')} | {cell('Corsica Ferries','retour')} | "
                     f"{cell('Corsica Linea','aller')} | {cell('Corsica Linea','retour')} | {eur(combo[d][2]) if d in combo else '—'} |")
        L += ['', f'## Toutes les offres du dernier relevé ({datetime.fromisoformat(today):%d.%m.%Y})', '',
              '| Sens | Compagnie | Départ | Cabine | Prix |', '|---|---|---|---|---|']
        for r in sorted((r for r in rows if r['jour_releve'] == today), key=lambda r: (r['sens'], r['prix_eur'])):
            L.append(f"| {r['sens']} | {r['compagnie']} | {JOURS[datetime.fromisoformat(r['date_depart']).weekday()]} {datetime.fromisoformat(r['date_depart']):%d.%m} {r['heure']} | {r['cabine']} | {eur(r['prix_eur'])} |")
        L += ['', 'Données brutes : [prix.csv](prix.csv) · [minimums.csv](minimums.csv)']
    (OUT / 'README.md').write_text('\n'.join(L) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
