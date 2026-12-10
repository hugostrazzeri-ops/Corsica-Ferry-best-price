"""Prototype ponctuel Corsica Linea. Crée un dossier provisoire ; jamais de paiement.
Usage : python3 linea_devis.py --sens aller|retour --confirmer-simulation
Dépend de Playwright et Chromium. Non planifié automatiquement.
"""
import sqlite3, argparse
from datetime import datetime
from pathlib import Path
from contextlib import closing

DB=Path(__file__).resolve().parent/'tarifs.sqlite3'
PROVIDER='Corsica Linea / simulation ponctuelle'
SOURCE='https://www.corsicalinea.com/tsw/search/'
PKG='GOTA270719MRS-BIA / NUIT'
TRIPS={
 'aller': {'pkg':PKG,'day':'2027-07-19','from':'MARSEILLE','to':'BASTIA','route':'CONTINENT_CORSE','key':'aller:20270719:18:00:GOTA:A4I','provider':PROVIDER},
 'retour': {'pkg':'GOTA270807BIA-MRS / NUIT','day':'2027-08-07','from':'BASTIA','to':'MARSEILLE','route':'CORSE_CONTINENT','key':'retour:20270807:18:00:GOTA:A4I','provider':PROVIDER+' retour'}
}
def trip_for(a):
    pkg=(a.get('outwardVoyage') or {}).get('pkgKey')
    for direction,trip in TRIPS.items():
        if trip['pkg']==pkg:return direction,trip
    raise ValueError('Traversée inattendue')

def validate(a):
    """Fail closed if the supplier does not confirm the expected configuration."""
    if a.get('currencyKey')!='EUR' or a.get('returnVoyage'): raise ValueError('Devise ou trajet inattendu')
    v=a.get('outwardVoyage') or {}; inv=a.get('invoice') or {}
    direction, trip=trip_for(a)
    if v.get('departureDateTime')!=trip['day']+'T18:00:00' or v.get('portFrom')!=trip['from'] or v.get('portTo')!=trip['to']: raise ValueError('Traversée inattendue')
    passengers=v.get('passengers') or []; vehicles=v.get('vehicles') or []; cabins=v.get('installations') or []
    if sorted(x.get('ageCategory','') for x in passengers)!=['ADULT','ADULT','CHILD','CHILD'] or len(vehicles)!=1 or len(cabins)!=1: raise ValueError('Composition incomplète')
    car=vehicles[0]; dim=car.get('dimension') or {}; cabin=cabins[0]
    if car.get('priceCategory')!='CAR' or car.get('maker')!='SEAT' or car.get('model')!='ARONA' or car.get('fuelType')!='ESSENCE' or dim.get('height')!=1.99 or not isinstance(dim.get('length'),(float,int)) or dim['length']<4.138: raise ValueError('Véhicule ou dimensions non confirmés')
    if cabin.get('code')!='A4I' or cabin.get('type')!='CABINE' or cabin.get('capacity',0)<4 or cabin.get('occupancy')!=4 or any(not x.get('hasInstallation') or x.get('installationSeqN')!=cabin.get('seqN') for x in passengers): raise ValueError('Cabine pour quatre non confirmée')
    value=inv.get('grandTotal')
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not 0<value<100000: raise ValueError('Total invalide')
    return round(value,2)

def save(a,checked_at=None):
    """Write only validated, non-personal, non-secret observations."""
    amount=validate(a); direction,trip=trip_for(a); stamp=checked_at or datetime.now().astimezone().isoformat(timespec='seconds')
    note=('Simulation ponctuelle Corsica Linea ; cabine privée A4I 4 lits pour les 4 passagers ; '
          'SEAT Arona essence, hauteur 1,99 m, longueur 4,14 m, largeur 1,78 m ; '
          'enfants classés 2 à moins de 12 ans (âges exacts non transmis). Tarif standard, prix et disponibilité à confirmer.')
    with closing(sqlite3.connect(DB,timeout=30)) as c, c:
        run=c.execute("INSERT INTO refresh_runs(started_at,finished_at,status,message,provider,count) VALUES(?,?,'succès','Simulation ponctuelle vérifiée',?,1)",(stamp,stamp,trip['provider'])).lastrowid
        c.execute('''INSERT INTO quotes(direction,port,company,departure_date,departure_time,price,accommodation,source,notes,checked_at,kind,return_date,return_time,return_port,refresh_id,offer_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(direction,'Marseille','Corsica Linea · simulation ponctuelle',trip['day'],'18:00',amount,'Cabine',SOURCE,note,stamp,'voyage','','','',run,trip['key']))
    return amount

def run():
    # An explicit flag makes the side effect clear; there is no scheduler.
    parser=argparse.ArgumentParser(description='Simulation ponctuelle, sans paiement ; crée un dossier provisoire.')
    parser.add_argument('--sens',choices=['aller','retour'],default='aller')
    parser.add_argument('--confirmer-simulation',action='store_true')
    args=parser.parse_args()
    if not args.confirmer_simulation:
        print('Ce test crée un dossier de réservation provisoire verrouillé, sans paiement ni confirmation. Il tente de le déverrouiller à la fin, mais la libération ne peut pas être garantie en cas de panne. Relancez avec --confirmer-simulation pour accepter.'); return 2
    trip=TRIPS[args.sens]
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print('Installer Playwright et Chromium : voir README.');return 2
    final=None; unlocked=False; key=None
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True); ctx=browser.new_context(locale='fr-FR'); page=ctx.new_page(); holder=[]
        def capture(r):
            if r.request.method=='POST' and r.url=='https://www.corsicalinea.com/tsw/api/reservations' and r.status==200:
                try:
                    a=r.json(); k=a.get('key')
                    if isinstance(k,str) and k: holder.append(k)
                except Exception: pass
        page.on('response',capture)
        try:
            page.goto(SOURCE+'departure/crossing?route='+trip['route']+'&vehicles=CAR&outwardDate='+trip['day']+'&passengers=ADULT,ADULT,CHILD,CHILD',wait_until='domcontentloaded',timeout=60000)
            try: page.get_by_text('Continuer sans accepter').click(timeout=8000)
            except Exception: pass
            selected=page.get_by_text('A GALEOTTA',exact=True).filter(visible=True).nth(1)
            selected.wait_for(timeout=50000)
            try: page.get_by_text('Continuer sans accepter').click(timeout=2500)
            except Exception: pass
            selected.locator('xpath=ancestor::app-matrix-item').click(); page.get_by_role('button',name='Etape suivante').click()
            page.locator('select[formcontrolname=maker]').wait_for(timeout=50000)
            if len(holder)!=1: raise ValueError('Dossier provisoire non identifié ; aucune donnée enregistrée')
            key=holder[0]
            # Confirm the departure immediately before changing vehicle/cabin.
            url='https://www.corsicalinea.com/tsw/api/reservations/'+key
            r=ctx.request.get(url,timeout=20000)
            if not r.ok or (r.json().get('outwardVoyage') or {}).get('pkgKey')!=trip['pkg']: raise ValueError('Traversée inattendue')
            page.locator('select[formcontrolname=maker]').select_option('SEAT')
            page.locator('select[formcontrolname=model] option[value=ARONA]').wait_for(state='attached',timeout=20000)
            page.locator('select[formcontrolname=model]').select_option('ARONA'); page.locator('select[formcontrolname=fuel]').select_option('ESSENCE')
            page.wait_for_timeout(3000); page.get_by_text('J’embarque un élément sur le toit').click()
            page.locator('input[formcontrolname=height]').fill('1.99');page.locator('input[formcontrolname=height]').blur();page.wait_for_timeout(5000)
            row=page.get_by_text('Cabine avec Sanitaires Privés - 4 lits - intérieure',exact=True).first
            row.locator('xpath=ancestor::*[.//app-quantity-editor][1]').locator('app-quantity-editor button').last.click();page.wait_for_timeout(4000)
            r=ctx.request.get(url,timeout=20000)
            if not r.ok: raise ValueError('Récapitulatif inaccessible')
            final=r.json(); validate(final)
        except Exception as exc:
            # Avoid printing response bodies, reservation identifiers or session cookies.
            print('Simulation incomplète :',type(exc).__name__,flush=True)
        finally:
            if holder and len(holder)==1:
                try:
                    r=ctx.request.patch('https://www.corsicalinea.com/tsw/api/reservations/'+holder[0]+'/unlock',timeout=20000)
                    unlocked=r.status==204
                except Exception: pass
            browser.close()
    if not unlocked:
        print('Déverrouillage non confirmé : aucune observation enregistrée. Vérifiez auprès de la compagnie si nécessaire.'); return 1
    if final is None: return 1
    print('Dossier déverrouillé (réponse HTTP 204). Prix observé :',f'{save(final):.2f}','EUR ; détails et conditions à confirmer avant achat.');return 0

if __name__=='__main__': raise SystemExit(run())
