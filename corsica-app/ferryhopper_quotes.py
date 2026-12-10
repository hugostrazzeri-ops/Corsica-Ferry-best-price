"""Unofficial Ferryhopper quote capture; read-only, never issues tickets or reservations."""
import json, sqlite3, time, urllib.request, urllib.parse
from datetime import datetime,date,timedelta
from pathlib import Path
import ferryhopper
DB=Path(__file__).resolve().parent/'tarifs.sqlite3'
URL='https://microapi.ferryhopper.com/ferry-providers/pricing'
PROVIDER='Ferryhopper / Corsica Ferries'
def now():return datetime.now().astimezone().isoformat(timespec='seconds')
def price_trip(trip,code):
 dep=trip['departure']; origin=trip['origin']; dest=trip['destination']
 pax=[{'ClassAbbr':code,'PassengerIndex':i,'PassType':'AD' if i<2 else 'CH','Discount':'DEF','DiscountCategory':'AD' if i<2 else 'CH4-11','FareCode':'ST','CabinOccupancyMode':'','Loyalty':'','ResidenceNumber':''} for i in range(4)]
 ext={'Source':'CorsicaFerries','DepDate':dep['date'],'Deptime':dep['time'].replace(':',''),'DepStation':origin,'ArrStation':dest,'Company':'COF','VesselID':trip['vessel'],'TravelIns':'','SpecialCode':'','PromoCode':'','PricingPerPassenger':pax,'PricingPerVehicle':[{'VehicleType':'CAR2','Meters':'500','Discount':'DEF','Height':'220','FareCode':'','SpecialType':'','Loyalty':'','DriverIndex':0,'vehicleFuelType':'PETROL_DIESEL','vehicleCategory':22}],'PricingPerPet':[],'PricingPerService':[],'ClassAnalysis':[{'ClassAbbr':code,'ClassResType':'W','Quantity':1,'Category':'CABIN','Capacity':4,'UpDownBed':'','PassengerIndexes':[0,1,2,3]}]}
 body={'lang':'fr','currency':'EUR','pricing':{'pricingRequests':[{'tripIndex':0,'ItineraryPricingRequestExt':ext,'extraAttributes':{'promoCodes':['JK'],'offerInfo':{'offerSelectedFromBackend':None,'offerSendToProvider':None,'tariffSendToProvider':None},'wantsCampingOnBoard':False},'DiscountFlags':{'wantsEarlyBooking':False}}]}}
 req=urllib.request.Request(URL,data=json.dumps(body).encode(),headers={'Accept':'application/json','Content-Type':'application/json','User-Agent':'CorsicaMarket/1.0 (personal read-only quote)','Origin':'https://www.ferryhopper.com','Referer':'https://www.ferryhopper.com/'},method='POST')
 with urllib.request.urlopen(req,timeout=30) as r:
  if 'application/json' not in r.headers.get('content-type',''):raise ValueError('Format de tarif inconnu')
  raw=r.read(1_000_001)
  if len(raw)>1_000_000:raise ValueError('Réponse trop volumineuse')
  v=json.loads(raw)
 if not isinstance(v,list) or len(v)!=1:raise ValueError('Réponse tarifaire incomplète')
 v=v[0]
 if v.get('Status')!='000':raise ValueError('Tarification refusée ou indisponible')
 if v.get('Currency')!='EUR' or (v.get('DepDate'),v.get('Deptime'),v.get('DepStation'),v.get('ArrStation'),v.get('Company'))!=(dep['date'],dep['time'].replace(':',''),origin,dest,'COF'):raise ValueError('Trajet ou devise inattendu')
 if len(v.get('PricesPerPassenger',[]))!=4 or len(v.get('PricesPerVehicle',[]))!=1:raise ValueError('Composition incomplète')
 cents=v.get('totalTicketsPriceInCents')
 if not isinstance(cents,int) or isinstance(cents,bool) or not 0<cents<10_000_000:raise ValueError('Prix invalide')
 return cents/100

def sync():
 with sqlite3.connect(DB,timeout=30) as c:
  run=c.execute("INSERT INTO refresh_runs(started_at,status,provider) VALUES(?,?,?)",(now(),'en cours',PROVIDER)).lastrowid
 try:
  records=[];seen=set();tested=0
  for direction,center,origin,dest in [('aller',date(2027,7,19),'SVN','BIA'),('retour',date(2027,8,7),'BIA','SVN')]:
   for delta in range(-2,3):
    day=(center+timedelta(days=delta)).strftime('%Y%m%d');trips=ferryhopper.get_day(origin,dest,day);time.sleep(.4)
    for t in trips:
     if t.get('company')!='COF' or t.get('provider')!='CorsicaFerries' or t.get('origin')!=origin or t.get('destination')!=dest or t.get('available') is not True or t.get('cabins') is not True or t.get('garaze') is not True:continue
     dep=t.get('departure',{});dt=datetime.strptime(dep.get('date','')+' '+dep.get('time',''),'%Y%m%d %H:%M')
     if dt.strftime('%Y%m%d')!=day:raise ValueError('Date de traversée inattendue')
     classes=t.get('classes')
     if not isinstance(classes,list):raise ValueError('Cabines non listées')
     for code in ('HO4','CC4'):
      matches=[x for x in classes if x.get('abbr')==code and x.get('type')=='CABIN' and x.get('whole',0)>0 and x.get('isDisabled') is False]
      if not matches:continue
      tested+=1
      if tested>100:raise ValueError('Trop de traversées dans la réponse')
      value=price_trip(t,code);time.sleep(.4)
      key=f'{direction}:{day}:{dep["time"]}:{t["vessel"]}:{code}'
      if key in seen:raise ValueError('Traversée dupliquée')
      seen.add(key)
      link='https://www.ferryhopper.com/fr/booking/results?'+urllib.parse.urlencode({'itinerary':origin+','+dest,'dates':day},safe=',')
      note=f'Cabine entière 4 lits ({code}), non remboursable ; voiture avec coffre, gabarit tarifaire 5 m × 2,20 m ; carburant essence confirmé, catégorie tarifaire essence/diesel. Tarif et disponibilité à confirmer.'
      records.append((direction,'Savone','Corsica Ferries · Ferryhopper',dt.date().isoformat(),dt.strftime('%H:%M'),value,'Cabine',link,note,now(),'voyage','','','',run,key))
  with sqlite3.connect(DB,timeout=30) as c:
   c.executemany('''INSERT INTO quotes(direction,port,company,departure_date,departure_time,price,accommodation,source,notes,checked_at,kind,return_date,return_time,return_port,refresh_id,offer_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',records)
   c.execute('UPDATE refresh_runs SET status=?,finished_at=?,message=?,count=? WHERE id=?',('succès',now(),f'{len(records)} devis avec cabine',len(records),run))
  print(PROVIDER,len(records),'devis avec cabine',flush=True)
 except Exception as e:
  with sqlite3.connect(DB,timeout=30) as c:c.execute('UPDATE refresh_runs SET status=?,finished_at=?,message=? WHERE id=?',('échec',now(),'Relevé incomplet : source ou tarification indisponible.',run))
  print(PROVIDER,'échec',type(e).__name__,str(e)[:160],flush=True)
if __name__=='__main__':sync()
