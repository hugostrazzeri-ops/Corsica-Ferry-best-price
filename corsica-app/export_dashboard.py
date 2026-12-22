#!/usr/bin/env python3
"""Construit docs/data.json (tableau de bord GitHub Pages) et détecte les alertes de baisse.

Base analytique : un point par jour de relevé (dernier cycle réussi du jour) et par offre
(sens + date + heure + navire + cabine). Rien n'est extrapolé : les indicateurs ne portent
que sur les prix réellement observés.
"""
import json, sqlite3, statistics
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import ferryhopper_quotes, linea_auto, fenetres

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'tarifs.sqlite3'
DOCS = ROOT.parent / 'docs'
TZ = ZoneInfo('Europe/Zurich')
PROVIDERS = {ferryhopper_quotes.PROVIDER: 'Corsica Ferries', linea_auto.PROVIDER: 'Corsica Linea'}
DEPARTS = {'aller': fenetres.ALLER_CIBLE, 'retour': fenetres.RETOUR_MAX}
ALERT_DROP_PCT = 3.0  # alerte si le meilleur A+R baisse d'au moins 3 % ou atteint un plus bas


def to_local(ts):
    d = datetime.fromisoformat(ts)
    if d.tzinfo is None:
        d = d.replace(tzinfo=ZoneInfo('UTC'))
    return d.astimezone(TZ)


def slots_for(rows):
    """Associe chaque cycle (refresh_id) à l'heure réelle du relevé 'AAAA-MM-JJTHH:MM'.
    Les cycles des deux compagnies lancés à moins de 30 min d'écart forment un même relevé."""
    starts = sorted({(to_local(r['started_at']), r['refresh_id']) for r in rows})
    out, label, prev = {}, None, None
    for t, rid in starts:
        if prev is None or (t - prev).total_seconds() > 1800:
            label = t.strftime('%Y-%m-%dT%H:%M')
        out[rid] = label
        prev = t
    return out


def jour(slot):
    return date.fromisoformat(slot[:10])


def x_jours(slot):
    d = datetime.fromisoformat(slot)
    return d.toordinal() + d.hour / 24 + d.minute / 1440


def derniers_7j(points):
    if not points:
        return []
    fin = x_jours(points[-1][0])
    return [p for p in points if fin - x_jours(p[0]) <= 7.01]


def slope_per_day(points):
    """Pente (€/jour) par moindres carrés sur [(jour_iso, prix)]."""
    if len(points) < 3:
        return None
    xs = [x_jours(d) for d, _ in points]
    ys = [p for _, p in points]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return None if den == 0 else round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den, 2)


def build():
    with sqlite3.connect(DB) as c:
        c.row_factory = sqlite3.Row
        ph = ','.join('?' * len(PROVIDERS))
        rows = [dict(r) for r in c.execute(
            "SELECT q.direction, q.port, q.departure_date, q.departure_time, q.price, q.offer_key, q.refresh_id, "
            "r.started_at, r.provider FROM quotes q JOIN refresh_runs r ON r.id=q.refresh_id "
            f"WHERE r.status='succès' AND r.provider IN ({ph}) AND q.offer_key!='' ORDER BY q.id", tuple(PROVIDERS))]
        runs = [dict(r) for r in c.execute(
            f"SELECT provider, started_at, status, count FROM refresh_runs WHERE provider IN ({ph}) ORDER BY id", tuple(PROVIDERS))]

    slot_of = slots_for(rows)
    last_run = {}
    for r in rows:
        k = (slot_of[r['refresh_id']], r['provider'])
        last_run[k] = max(last_run.get(k, 0), r['refresh_id'])

    offers = {}
    for r in rows:
        day = slot_of[r['refresh_id']]
        if last_run[(day, r['provider'])] != r['refresh_id']:
            continue
        if not fenetres.dans_fenetre(r['direction'], r['departure_date']):
            continue
        key = r['offer_key']
        o = offers.setdefault(key, {
            'key': key, 'company': PROVIDERS[r['provider']], 'sens': r['direction'], 'port': r['port'],
            'depart': r['departure_date'], 'heure': r['departure_time'], 'cabine': key.rsplit(':', 1)[-1],
            'points': {}})
        o['points'][day] = round(r['price'], 2)

    days = sorted({d for o in offers.values() for d in o['points']})
    last_day = days[-1] if days else None
    for o in offers.values():
        pts = sorted(o['points'].items())
        prices = [p for _, p in pts]
        o['points'] = [[d, p] for d, p in pts]
        o['actif'] = bool(pts) and pts[-1][0] == last_day
        o['dernier'] = prices[-1]
        o['min'], o['max'] = min(prices), max(prices)
        o['moyenne'] = round(statistics.fmean(prices), 2)
        o['variation_veille'] = round(prices[-1] - prices[-2], 2) if len(prices) > 1 else None
        o['pente_jour'] = slope_per_day(pts)
        o['pente_7j'] = slope_per_day(derniers_7j(pts))
        o['nb_hausses'] = sum(1 for a, b in zip(prices, prices[1:]) if b > a + 0.005)
        o['nb_baisses'] = sum(1 for a, b in zip(prices, prices[1:]) if b < a - 0.005)

    # Meilleur prix par jour, sens et compagnie (offres présentes ce jour-là)
    pmap = {k: dict(o['points']) for k, o in offers.items()}
    daily = []
    for d in days:
        row = {'jour': d}
        for sens in ('aller', 'retour'):
            for comp in (None, *PROVIDERS.values()):
                cands = [(pmap[k][d], o) for k, o in offers.items()
                         if o['sens'] == sens and d in pmap[k] and (comp is None or o['company'] == comp)]
                label = sens if comp is None else f"{sens}|{comp}"
                if cands:
                    p, o = min(cands, key=lambda t: t[0])
                    row[label] = p
                    if comp is None:
                        row[f'{sens}_offre'] = o['key']
                row[f'{label}_nb'] = len(cands)
        if 'aller' in row and 'retour' in row:
            row['ar'] = round(row['aller'] + row['retour'], 2)
        soirs = {sens: [pmap[k][d] for k, o in offers.items() if o['sens'] == sens and d in pmap[k] and o['heure'] >= fenetres.SOIR]
                 for sens in ('aller', 'retour')}
        if soirs['aller'] and soirs['retour']:
            row['ar_soir'] = round(min(soirs['aller']) + min(soirs['retour']), 2)
        daily.append(row)

    ar = [(r['jour'], r['ar']) for r in daily if 'ar' in r]
    analyse = {'nb_releves': len(days), 'premier': days[0] if days else None, 'dernier': last_day}
    if ar:
        vals = [v for _, v in ar]
        cur = vals[-1]
        analyse.update({
            'ar_actuel': cur, 'ar_min': min(vals), 'ar_max': max(vals),
            'ar_min_jour': ar[vals.index(min(vals))][0],
            'ar_moyenne': round(statistics.fmean(vals), 2),
            'ar_veille': round(cur - vals[-2], 2) if len(vals) > 1 else None,
            'ar_7j': (lambda w: round(cur - w[0][1], 2) if len(w) > 1 and x_jours(ar[-1][0]) - x_jours(w[0][0]) > 5 else None)(derniers_7j(ar)),
            'ar_pente_7j': slope_per_day(derniers_7j(ar)),
            'ar_pente_tout': slope_per_day(ar),
            'position': round((cur - min(vals)) / (max(vals) - min(vals)) * 100) if max(vals) > min(vals) else None,
        })
        analyse['jours_avant_depart'] = (DEPARTS['aller'] - jour(last_day)).days

    # Jour de la semaine des variations (sur toutes les offres)
    dow = {i: {'hausses': 0, 'baisses': 0} for i in range(7)}
    creneau = {c: {'hausses': 0, 'baisses': 0} for c in ('matin', 'soir')}
    for o in offers.values():
        for (d0, p0), (d1, p1) in zip(o['points'], o['points'][1:]):
            wd = jour(d1).weekday(); cr = 'soir' if datetime.fromisoformat(d1).hour >= 14 else 'matin'
            if p1 > p0 + 0.005: dow[wd]['hausses'] += 1; creneau[cr]['hausses'] += 1
            elif p1 < p0 - 0.005: dow[wd]['baisses'] += 1; creneau[cr]['baisses'] += 1
    analyse['jours_semaine'] = [dow[i] for i in range(7)]
    analyse['creneaux'] = creneau

    last_runs = {}
    for r in runs:
        last_runs[PROVIDERS[r['provider']]] = {'debut': r['started_at'], 'statut': r['status'], 'offres': r['count']}

    reco = recommandation(offers, daily, len(days))
    analyse['signal'] = {k: reco[k] for k in ('niveau', 'titre', 'texte')} if reco else signal(analyse) if ar else None
    return {'recommandation': reco, 'genere': datetime.now(TZ).isoformat(timespec='minutes'), 'departs': {k: v.isoformat() for k, v in DEPARTS.items()},
            'sources': last_runs, 'jours': days, 'propositions': propositions(offers), 'soir': combos_soir(offers, daily), 'fenetres': {'aller': [fenetres.ALLER[0].isoformat(), fenetres.ALLER[-1].isoformat()], 'retour': [fenetres.RETOUR[0].isoformat(), fenetres.RETOUR[-1].isoformat()]}, 'quotidien': daily, 'analyse': analyse,
            'offres': sorted(offers.values(), key=lambda o: (o['sens'], o['depart'], o['heure'], o['company'], o['cabine']))}


def combos_soir(offers, days):
    """Grille jour aller × jour retour des meilleures combinaisons du soir (dernier relevé)."""
    act = [o for o in offers.values() if o['actif'] and o['heure'] >= fenetres.SOIR]
    pick = lambda o: {x: o[x] for x in ('key', 'company', 'port', 'depart', 'heure', 'cabine', 'dernier', 'variation_veille', 'min')}
    best = {}
    for sens in ('aller', 'retour'):
        for o in act:
            if o['sens'] == sens and (o['depart'] not in best.get(sens, {}) or o['dernier'] < best[sens][o['depart']]['dernier']):
                best.setdefault(sens, {})[o['depart']] = o
    grille, liste = [], []
    for da in [d.isoformat() for d in fenetres.ALLER]:
        ligne = {'aller': da, 'cellules': []}
        for dr in [d.isoformat() for d in fenetres.RETOUR]:
            a, r = best.get('aller', {}).get(da), best.get('retour', {}).get(dr)
            if a and r:
                c = {'retour': dr, 'total': round(a['dernier'] + r['dernier'], 2),
                     'nuits': (date.fromisoformat(dr) - date.fromisoformat(da)).days}
                ligne['cellules'].append(c)
                liste.append({**c, 'aller_offre': pick(a), 'retour_offre': pick(r)})
            else:
                ligne['cellules'].append({'retour': dr, 'total': None})
        grille.append(ligne)
    liste.sort(key=lambda c: c['total'])
    prev = [r for r in days if 'ar_soir' in r]
    return {'aller_jours': [d.isoformat() for d in fenetres.ALLER], 'retour_jours': [d.isoformat() for d in fenetres.RETOUR],
            'grille': grille, 'top': liste[:5],
            'veille': prev[-2]['ar_soir'] if len(prev) > 1 else None,
            'plus_bas': min(r['ar_soir'] for r in prev) if prev else None}


def propositions(offers):
    """3 combinaisons aller + retour parmi les offres du dernier relevé, chacune selon un critère."""
    act = [o for o in offers.values() if o['actif']]
    al = [o for o in act if o['sens'] == 'aller']
    re_ = [o for o in act if o['sens'] == 'retour']
    combos = sorted(((a['dernier'] + r['dernier'], a, r) for a in al for r in re_), key=lambda t: t[0])
    ecart = lambda o: abs((date.fromisoformat(o['depart']) - DEPARTS[o['sens']]).days)
    nuit = lambda o: o['heure'] >= '18:00'
    criteres = [
        ('Le moins cher', 'Meilleur total aller + retour, toutes dates de la fenêtre.', lambda a, r: True),
        ('Au plus près des dates prévues', 'Aller à 1 jour maximum du 19 juillet, retour le 6 ou le 7 août.', lambda a, r: ecart(a) <= 1 and ecart(r) <= 1),
        ('Traversées du soir', 'Départs à partir de 18 h dans les deux sens : la cabine sert vraiment, journée sur place préservée.', lambda a, r: nuit(a) and nuit(r)),
    ]
    out, pris = [], set()
    for titre, texte, ok in criteres:
        for total, a, r in combos:
            k = (a['key'], r['key'])
            if k in pris or not ok(a, r):
                continue
            pris.add(k)
            var = [o['variation_veille'] for o in (a, r) if o['variation_veille'] is not None]
            sejour = (date.fromisoformat(r['depart']) - date.fromisoformat(a['depart'])).days
            pick = lambda o: {x: o[x] for x in ('key', 'company', 'port', 'depart', 'heure', 'cabine', 'dernier', 'variation_veille', 'min')}
            out.append({'titre': titre, 'critere': texte, 'total': round(total, 2),
                        'variation': round(sum(var), 2) if var else None, 'nuits_sur_place': sejour,
                        'aller': pick(a), 'retour': pick(r)})
            break
    return out


def verdict_trajet(o):
    p7 = o.get('pente_7j')
    hausse_min = o['dernier'] - o['min']
    if p7 is not None and p7 > 0.75:
        return 'hausse'
    if p7 is not None and p7 < -0.75:
        return 'baisse'
    if p7 is None and o['variation_veille'] and o['variation_veille'] > 0 and hausse_min > 0.05 * o['min']:
        return 'hausse'
    return 'stable'


def recommandation(offers, daily, nb_releves):
    act = [o for o in offers.values() if o['actif'] and o['heure'] >= fenetres.SOIR]
    if not act:
        return None
    for o in act:
        o['verdict'] = verdict_trajet(o)
    pick = lambda o: {x: o.get(x) for x in ('key', 'company', 'port', 'depart', 'heure', 'cabine', 'dernier', 'min', 'max', 'pente_7j', 'verdict', 'variation_veille')}
    al = [o for o in act if o['sens'] == 'aller']
    re_ = [o for o in act if o['sens'] == 'retour']
    combos = sorted(((a['dernier'] + r['dernier'], a, r) for a in al for r in re_), key=lambda t: t[0])
    if not combos:
        return None
    total, a, r = combos[0]
    stable = next((c for c in combos if c[1]['verdict'] != 'hausse' and c[2]['verdict'] != 'hausse'), None)

    # Historique de la combinaison recommandée (relevés où les deux trajets ont été vus)
    pa, pr = dict(a['points']), dict(r['points'])
    hist = [[d, round(pa[d] + pr[d], 2)] for d in sorted(set(pa) & set(pr))]
    serie = [(row['jour'], row['ar_soir']) for row in daily if 'ar_soir' in row]
    soir_min = min(v for _, v in serie) if serie else None
    soir_jour_min = next(d for d, v in serie if v == soir_min) if serie else None

    montants = [o for o in (a, r) if o['verdict'] == 'hausse']
    if nb_releves < 10:
        niveau, titre = 'attente', 'Collecte en cours'
        texte = f"{nb_releves} relevé(s) seulement : verdict indicatif."
    elif montants:
        o = montants[0]
        niveau, titre = 'alerte', f"{o['sens'].capitalize()} du {datetime.fromisoformat(o['depart']):%d.%m} en hausse"
        texte = (f"Ce trajet monte d'environ {o['pente_7j']:+.1f} €/jour sur 7 jours ({o['min']:.0f} € au plus bas, {o['dernier']:.0f} € aujourd'hui). "
                 "Attendre risque de coûter plus cher : réserver ce trajet rapidement")
        if stable and (stable[1]['key'], stable[2]['key']) != (a['key'], r['key']):
            texte += f", ou basculer sur la solution stable à {stable[0]:.0f} € (+{stable[0] - total:.0f} €)."
        else:
            texte += '.'
    elif all(o['verdict'] == 'baisse' for o in (a, r)):
        niveau, titre = 'neutre', 'Prix en baisse'
        texte = 'Les deux trajets baissent : on peut patienter et attendre une alerte.'
    else:
        niveau, titre = 'bon', 'Prix stables'
        texte = (f"Aucun des deux trajets ne monte. Combinaison à {total - (hist and min(v for _, v in hist) or total):.0f} € de son plus bas observé : "
                 "réserver quand les horaires sont décidés, sans urgence.")
    return {'niveau': niveau, 'titre': titre, 'texte': texte, 'total': round(total, 2),
            'aller': pick(a), 'retour': pick(r), 'historique': hist,
            'nuits': (date.fromisoformat(r['depart']) - date.fromisoformat(a['depart'])).days,
            'plan_b': None if not stable or (stable[1]['key'], stable[2]['key']) == (a['key'], r['key']) else
                      {'total': round(stable[0], 2), 'aller': pick(stable[1]), 'retour': pick(stable[2]),
                       'nuits': (date.fromisoformat(stable[2]['depart']) - date.fromisoformat(stable[1]['depart'])).days},
            'soir_min': soir_min, 'soir_min_jour': soir_jour_min}


def signal(a):
    n = a['nb_releves']
    if n < 14:
        return {'niveau': 'attente', 'titre': 'Collecte en cours',
                'texte': f"{n} relevé(s) seulement (2 par jour). Il faut au moins 7 jours pour dégager une tendance, idéalement 3–4 semaines."}
    cur, mn = a['ar_actuel'], a['ar_min']
    pente = a.get('ar_pente_7j') or 0
    if cur <= mn * 1.01:
        return {'niveau': 'bon', 'titre': 'Au plus bas observé',
                'texte': 'Le meilleur aller + retour est à son minimum depuis le début du suivi. Bon moment pour réserver si les horaires conviennent.'}
    if pente > 1:
        return {'niveau': 'alerte', 'titre': 'Tendance à la hausse',
                'texte': f"+{pente:.0f} €/jour en moyenne sur 7 jours (14 relevés). Attendre comporte un risque ; envisager de réserver."}
    if pente < -1:
        return {'niveau': 'neutre', 'titre': 'Tendance à la baisse',
                'texte': f"{pente:.0f} €/jour en moyenne sur 7 jours (14 relevés). On peut patienter en surveillant les alertes."}
    return {'niveau': 'neutre', 'titre': 'Prix stables',
            'texte': f"Aucune tendance nette sur 7 jours. Prix actuel {cur - mn:.0f} € au-dessus du plus bas observé."}


def alert(data):
    """Texte d'alerte si le meilleur A+R vient de baisser nettement ou d'atteindre un plus bas."""
    q = [r for r in data['quotidien'] if 'ar_soir' in r]
    if len(q) < 2:
        return None
    cur, prev = q[-1]['ar_soir'], q[-2]['ar_soir']
    prev_min = min(r['ar_soir'] for r in q[:-1])
    drop_pct = (prev - cur) / prev * 100
    if cur < prev_min - 0.005 or drop_pct >= ALERT_DROP_PCT:
        reco = data.get('recommandation') or {}
        lines = [f"Meilleure combinaison du soir (départs dès 18 h) : **{cur:.2f} €** (relevé précédent {prev:.2f} €, plus bas précédent {prev_min:.2f} €).", '']
        for sens in ('aller', 'retour'):
            o = reco.get(sens)
            if o:
                lines.append(f"- {sens.capitalize()} : {o['dernier']:.2f} € — {o['company']}, {o['port']}, {o['depart']} à {o['heure']} ({o['cabine']})")
        lines += ['', 'Devis indicatifs, à confirmer sur le site du vendeur avant achat.']
        title = ('Nouveau plus bas' if cur < prev_min - 0.005 else f'Baisse de {drop_pct:.0f} %') + f' : {cur:.0f} € aller + retour du soir'
        return title, '\n'.join(lines)
    return None


def main():
    DOCS.mkdir(exist_ok=True)
    data = build()
    (DOCS / 'data.json').write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    a = alert(data)
    out = ROOT.parent / 'alerte.md'
    if a:
        out.write_text(a[0] + '\n' + a[1] + '\n', encoding='utf-8')
        print('Alerte :', a[0], flush=True)
    elif out.exists():
        out.unlink()
    print('Tableau de bord :', len(data['offres']), 'offres,', len(data['jours']), 'jour(s)', flush=True)


if __name__ == '__main__':
    main()
