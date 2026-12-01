"""Free-only history adapters. No scraping, no paid fallback, no raw payload logs.
External identifiers must originate in the user's input/documents, not MyCarPlate.
Public French recall catalogue is downloaded independently of any vehicle lookup.
"""
import json
import os
import re
import sqlite3
import time
import threading
import unicodedata
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
import requests
import database

VIN = re.compile(r'[A-HJ-NPR-Z0-9]{17}', re.ASCII)
RECALL_URL = 'https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/rappelconso-v2-gtin-espaces/records'
AUCTION_URL = 'https://apibara.tech/api/v1/vehicle-auction/vehicles/'
MOT_URL = 'https://history.mot.api.gov.uk/v1/trade/vehicles/vin/'
MOT_REG_URL = 'https://history.mot.api.gov.uk/v1/trade/vehicles/registration/'
LOCK = threading.Lock()
TOKEN = (None, 0, None)

class SourceError(Exception):
    def __init__(self, status): self.status = status


def flag(name, default='0'):
    return os.getenv(name, default).strip().lower() in {'1','true','yes','on'}


def clean(value, limit=220):
    if not isinstance(value,(str,int,float)) or isinstance(value,bool): return ''
    s=' '.join(str(value).split())[:limit]
    return re.sub(r'https?://\S+|www\.\S+', '', s, flags=re.I).strip()


def integer(value, high=10_000_000):
    if isinstance(value,str) and re.fullmatch(r'[0-9]{1,10}',value): value=int(value)
    return value if type(value) is int and 0<=value<=high else None


def day(value, allow_future=False):
    try:
        d=date.fromisoformat(str(value)[:10].replace('.','-'))
        return d.isoformat() if allow_future or d<=date.today() else None
    except (TypeError,ValueError): return None


def vin_value(v):
    v=str(v or '').strip().upper()
    return v if VIN.fullmatch(v) else None


def obj(v): return v if isinstance(v,dict) else {}

def arr(v): return v if isinstance(v,list) else []


def request_json(method, url, *, params=None, headers=None, data=None, maximum=2_000_000):
    try:
        with requests.Session() as session:
            session.trust_env=False
            with session.request(method,url,params=params,headers={'Accept':'application/json',**(headers or {})},data=data,timeout=(5,18),stream=True,allow_redirects=False) as r:
                if r.status_code==404: raise SourceError('not_found')
                if r.status_code==429: raise SourceError('limit')
                if r.status_code in (401,403): raise SourceError('unauthorized')
                if r.status_code in (408, 504): raise SourceError('timeout')
                if r.status_code!=200: raise SourceError('unavailable')
                raw=bytearray(); start=time.monotonic()
                for chunk in r.iter_content(16384):
                    raw.extend(chunk)
                    if len(raw)>maximum: raise SourceError('invalid_response')
                    if time.monotonic()-start>25: raise SourceError('timeout')
                return json.loads(raw)
    except requests.Timeout:
        raise SourceError('timeout') from None
    except requests.RequestException:
        raise SourceError('communication_error') from None
    except (ValueError, UnicodeError):
        raise SourceError('invalid_response') from None


def reserve_auction(now=None):
    """At most 90 attempted requests per UTC calendar month, shared across users/restarts."""
    now=time.time() if now is None else now
    month=datetime.fromtimestamp(now,timezone.utc).strftime('%Y-%m')
    with closing(sqlite3.connect(database.DB_NAME,timeout=10,isolation_level=None)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('CREATE TABLE IF NOT EXISTS history_quota (source TEXT PRIMARY KEY, month TEXT NOT NULL, count INTEGER NOT NULL, next_request REAL NOT NULL)')
        row=conn.execute('SELECT month,count,next_request FROM history_quota WHERE source=?',('apibara',)).fetchone()
        count=row[1] if row and row[0]==month else 0
        if count>=90 or (row and now<row[2]): return False
        conn.execute('INSERT OR REPLACE INTO history_quota VALUES(?,?,?,?)',('apibara',month,count+1,now+2))
        return True


def auction_normalize(payload, vin):
    body=obj(payload)
    if body.get('ok') is not True or not isinstance(body.get('data'),dict): raise SourceError('invalid_response')
    root=body['data']
    if vin_value(root.get('vin'))!=vin: raise SourceError('identity_conflict')
    def lot(row):
        condition=obj(row.get('condition')); auction=obj(row.get('auction')); pricing=obj(row.get('pricing')); doc=obj(row.get('sale_document')); media=obj(row.get('media'))
        return {'platform':clean(row.get('platform'),30),'lot':clean(row.get('lot_number'),40),
                'date':day(auction.get('last_sold_day') or auction.get('auction_at') or row.get('ad')),
                'outcome':clean(auction.get('last_sold_status') or auction.get('state'),60),
                'price_usd':integer(pricing.get('last_sold_price_usd')) if clean(auction.get('last_sold_status')).casefold()=='sold' else None,
                'damage':clean(condition.get('primary_damage')),'secondary':clean(condition.get('secondary_damage')),
                'loss':clean(condition.get('loss')),'title':clean(doc.get('name')),
                'km':integer(obj(row.get('odometer')).get('km')),'photos':integer(media.get('thumbs_count'),10000),
                'location':clean(obj(row.get('location')).get('display'),100)}
    lots=[lot(root)]; seen={(lots[0]['platform'],lots[0]['lot'])}
    more=root.get('vin_lots')
    if isinstance(more,dict): more=more.get('data')
    for row in arr(more)[:50]:
        if not isinstance(row,dict) or vin_value(row.get('vin'))!=vin: continue
        item=lot(row); key=(item['platform'],item['lot'])
        if key not in seen and item['lot']: lots.append(item); seen.add(key)
    history=root.get('history')
    if isinstance(history,dict): history=history.get('history') or history.get('data')
    sales=[]
    for item in arr(history)[:80]:
        if not isinstance(item,dict) or (item.get('vin') and vin_value(item['vin'])!=vin): continue
        d=day(item.get('date'))
        if d: sales.append({'date':d,'platform':clean(item.get('platform'),30),'status':clean(item.get('status'),60),'price':integer(item.get('price'))})
    return {'status':'ok','lots':lots,'sales':sales,'consulted':date.today().isoformat()}


def auction_lookup(vin):
    key=os.getenv('APIBARA_API_KEY','').strip()
    if not flag('APIBARA_FREE_ONLY'): return {'status':'disabled'}
    if not key: return {'status':'missing_credentials'}
    if not vin_value(vin): return {'status':'no_identity'}
    try:
        if not reserve_auction(): return {'status':'limit'}
        payload=request_json('GET',AUCTION_URL+vin,params={'include':'history,vin_lots'},headers={'X-API-Key':key})
        return auction_normalize(payload,vin)
    except SourceError as e:
        if e.status=='limit':
            try:
                with closing(sqlite3.connect(database.DB_NAME,timeout=10)) as conn, conn:
                    conn.execute('UPDATE history_quota SET next_request=MAX(next_request,?) WHERE source=?',(time.time()+3600,'apibara'))
            except sqlite3.Error: pass
        return {'status':e.status}
    except (sqlite3.Error,TypeError,ValueError): return {'status':'unavailable'}


def mot_token():
    global TOKEN
    client=os.getenv('DVSA_CLIENT_ID','').strip(); secret=os.getenv('DVSA_CLIENT_SECRET','').strip()
    url=os.getenv('DVSA_TOKEN_URL','').strip(); scope=os.getenv('DVSA_SCOPE','https://tapi.dvsa.gov.uk/.default').strip()
    if not client or not secret or not url:
        raise SourceError('missing_credentials')
    # Prevent a misconfigured URL from sending credentials to another host.
    p=urlsplit(url)
    if p.scheme!='https' or p.netloc!='login.microsoftonline.com' or not re.fullmatch(r'/[A-Za-z0-9.-]+/oauth2/v2\.0/token',p.path) or p.query or p.fragment or not client or not secret or scope!='https://tapi.dvsa.gov.uk/.default':
        raise SourceError('not_configured')
    with LOCK:
        if TOKEN[0] and TOKEN[1]>time.monotonic() and TOKEN[2]==client: return TOKEN[0]
        body=obj(request_json('POST',url,data={'grant_type':'client_credentials','client_id':client,'client_secret':secret,'scope':scope},maximum=100_000))
        token=body.get('access_token'); expiry=integer(body.get('expires_in'),86400)
        if not isinstance(token,str) or not token or not expiry: raise SourceError('invalid_response')
        TOKEN=(token,time.monotonic()+max(0,expiry-60),client); return token


def mot_normalize(payload,vin):
    if isinstance(payload,list):
        if len(payload)!=1: raise SourceError('identity_conflict' if payload else 'not_found')
        payload=payload[0]
    row=obj(payload)
    if not row or (row.get('vin') and vin_value(row['vin'])!=vin): raise SourceError('identity_conflict')
    if not row.get('registration') or not isinstance(row.get('motTests'),list): raise SourceError('invalid_response')
    tests=[]; seen=set(); defects_truncated=False
    for test in row['motTests'][:500]:
        if not isinstance(test,dict): continue
        d=day(test.get('completedDate')); status=clean(test.get('testResult'),30).upper()
        if not d or status not in {'PASSED','FAILED'}: continue
        num=clean(test.get('motTestNumber'),40); km=integer(test.get('odometerValue'))
        unit=clean(test.get('odometerUnit'),10).upper()
        if clean(test.get('odometerResultType'),20).upper()!='READ' or unit not in {'MI','KM'}: km=None
        if km is not None and unit=='MI': km=round(km*1.609344)
        defects=[]
        if len(arr(test.get('defects',test.get('rfrAndComments'))))>50: defects_truncated=True
        for defect in arr(test.get('defects',test.get('rfrAndComments')))[:50]:
            if isinstance(defect,dict) and clean(defect.get('text')):
                defects.append({'text':clean(defect.get('text'),350),'type':clean(defect.get('type'),40),'dangerous':defect.get('dangerous') is True})
        fingerprint=num or (d,status,km,tuple(x['text'] for x in defects))
        if fingerprint in seen: continue
        seen.add(fingerprint); tests.append({'date':d,'result':status,'km':km,'defects':defects,'expiry':day(test.get('expiryDate'),allow_future=True)})
    return {'status':'ok','tests':sorted(tests,key=lambda t:t['date']),'registration':clean(row.get('registration'),20),'make':clean(row.get('make'),80),'model':clean(row.get('model'),80),'consulted':date.today().isoformat(),'truncated':len(row['motTests'])>500 or defects_truncated,'vin_echo':bool(vin and vin_value(row.get('vin'))==vin)}


def mot_lookup(vin):
    key=os.getenv('DVSA_API_KEY','').strip()
    if not flag('DVSA_ENABLED'): return {'status':'disabled'}
    if not key: return {'status':'missing_credentials'}
    if not vin_value(vin): return {'status':'no_identity'}
    try: return mot_normalize(request_json('GET',MOT_URL+vin,headers={'Authorization':'Bearer '+mot_token(),'X-API-Key':key}),vin)
    except SourceError as e: return {'status':e.status}
    except (ValueError,TypeError): return {'status':'unavailable'}


def uk_registration(value):
    # Modern GB format only: two letters, two digits, three letters.
    value = str(value or '').strip().upper()
    if not re.fullmatch(r'[A-Z]{2}[0-9]{2} ?[A-Z]{3}', value, re.ASCII):
        return None
    return value.replace(' ', '')


def mot_registration_lookup(registration):
    plate = uk_registration(registration)
    key = os.getenv('DVSA_API_KEY', '').strip()
    if not plate: return {'status':'no_identity'}
    if not flag('DVSA_ENABLED') or not key: return {'status':'not_configured'}
    if not flag('CONNECTORS_ALLOW_EXTERNAL', '1'): return {'status':'disabled'}
    try:
        payload = request_json('GET', MOT_REG_URL + plate, headers={'Authorization':'Bearer '+mot_token(),'X-API-Key':key})
        if isinstance(payload, list):
            if len(payload) != 1: raise SourceError('identity_conflict' if payload else 'not_found')
            payload = payload[0]
        row = obj(payload)
        if uk_registration(row.get('registration')) != plate: raise SourceError('identity_conflict')
        vin = vin_value(row.get('vin'))
        result = mot_normalize(row, vin)
        result['lookup_kind'] = 'registration'
        result['vin_echo'] = False  # no independently supplied VIN in a plate lookup
        first = day(row.get('registrationDate')) or day(row.get('firstUsedDate'))
        if first: result['first_registration'] = first
        result['fuel'] = clean(row.get('fuelType'), 60)
        result['engine_size'] = integer(row.get('engineSize'), 20000)
        return result
    except SourceError as e: return {'status':e.status}
    except (ValueError,TypeError): return {'status':'unavailable'}


def uk_mot_report(registration, mot):
    # Only this validated registration's official MOT data enters the analysis.
    from analyzer import analyze_detailed
    plate = uk_registration(registration)
    if not plate: raise ValueError('Matrícula UK inválida')
    mot = obj(mot)
    if mot.get('status') == 'ok' and (uk_registration(mot.get('registration')) != plate or mot.get('lookup_kind') != 'registration'):
        mot = {'status':'identity_conflict'}
    tests = mot.get('tests', []) if mot.get('status') == 'ok' else []
    events = [{'date':t['date'],'mileage':t['km'],'mileage_kind':'odometer','unit':'km','plate':plate,'source':'DVSA MOT','verified':True,'method':'API DVSA por matrícula'} for t in tests if t['km'] is not None]
    analysis = analyze_detailed(events, expected_plate=plate)
    fields = {k:mot[k] for k in ('make','model') if mot.get(k)} if mot.get('status') == 'ok' else {}
    if mot.get('status') == 'ok':
        if mot.get('first_registration'): fields['year'] = mot['first_registration'][:4]
        engine = ' · '.join(x for x in (mot.get('fuel'), f"{mot['engine_size']} cm³" if mot.get('engine_size') else '') if x)
        if engine: fields['engine'] = engine
    history = {'mot':mot,'auction':{'status':'no_identity'},'recalls':recall_candidates(fields.get('make'),fields.get('model'))}
    lines = [f'DOSSIÊ AUTOMÓVEL — {plate}', f'Risco documental: {analysis["risk_level"]} | Confiança: {analysis["confidence"]}', '', '1. Identificação']
    if fields:
        lines += [f'{label}: {fields[k]} (DVSA MOT)' for k,label in [('make','Marca'),('model','Modelo'),('year','Ano da primeira matrícula/utilização'),('engine','Motor')] if k in fields]
    if not fields: lines.append('Identificação não apurada.')
    lines += ['', '2. Quilometragem e histórico', f'Datas com leituras utilizáveis: {analysis["coverage"]["usable_dates"]}.']
    for e in analysis.get('timeline',[]): lines.append(f"• {e['date']} · {e['mileage']:,} km · DVSA MOT".replace(',',' '))
    for a in analysis.get('alerts',[]): lines.append('• '+a['message'])
    lines += ['', '3. Avaliação de mercado','Não apurada para esta consulta britânica.', '', '4. Campanhas de segurança'] + recall_lines(history) + ['', '5. Custos de utilização','Não apurados.', '', '6. Acidentes, furtos, encargos, importação e inspeções']
    lines += history_lines(history)
    if tests:
        lines.append(f"Total de defeitos registados: {sum(len(t['defects']) for t in tests)}. Defeitos históricos não comprovam o estado atual.")
        lines.append('A identificação pela matrícula não confirma o VIN nem a identidade física do veículo.')
    lines += ['', '7. Verificações antes da compra','Confirma os documentos e os defeitos históricos numa inspeção independente.']
    lines.extend('• '+q for q in analysis.get('questions',[])[:5])
    return '\n'.join(lines), fields, analysis, history, events


RDW_DEFECTS='https://opendata.rdw.nl/resource/a34c-vvps.json'
RDW_RECALLS='https://opendata.rdw.nl/resource/t49b-isb7.json'


def rdw_additional(plate):
    if not flag('CONNECTORS_ALLOW_EXTERNAL','1') or not re.fullmatch(r'[A-Z0-9]{6}',plate or ''):
        return {}
    def get(url,fields):
        try:
            rows=request_json('GET',url,params={'kenteken':plate,'$select':fields,'$limit':101})
            if not isinstance(rows,list) or any(not isinstance(r,dict) or r.get('kenteken')!=plate for r in rows): raise SourceError('identity_conflict')
            return {'status':'ok','records':rows[:100],'partial':len(rows)>100}
        except SourceError as e: return {'status':e.status}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(get,RDW_DEFECTS,'kenteken,meld_datum_door_keuringsinstantie_dt,gebrek_identificatie,soort_erkenning_omschrijving,aantal_gebreken_geconstateerd')
        b=pool.submit(get,RDW_RECALLS,'kenteken,referentiecode_rdw,code_status,status')
        return {'defects':a.result(),'recalls':b.result()}


def rdw_additional_lines(result):
    lines=[]; d=obj(result.get('defects')); r=obj(result.get('recalls'))
    if d.get('status')=='ok':
        rows=d['records']; lines.append(f'RDW — defeitos comunicados em inspeções: {len(rows)} registos devolvidos'+(' (parcial)' if d['partial'] else '')+'.')
        for e in rows[:25]:
            code=clean(e.get('gebrek_identificatie'),30); date_value=day(e.get('meld_datum_door_keuringsinstantie_dt'))
            lines.append(f"• {date_value or 'Data não apurada'} · código {code or 'N/D'} · {clean(e.get('soort_erkenning_omschrijving'),90)}")
        if len(rows)>25: lines.append('Apresentados 25 registos. Código oficial do defeito; não interpretado como sinistro.')
    elif d: lines.append('RDW — defeitos: '+LABELS.get(d.get('status'),'não apurado')+'.')
    if r.get('status')=='ok':
        rows=r['records']; lines.append(f'RDW — campanhas associadas à matrícula: {len(rows)} registos devolvidos'+(' (parcial)' if r['partial'] else '')+'.')
        for e in rows[:25]:
            status={'O':'Recolha pendente','P':'Fabricante comunicou reparação'}.get(clean(e.get('code_status')).upper(),'Estado não apurado')
            lines.append(f"• {clean(e.get('referentiecode_rdw'),40)} · {status}")
        if len(rows)>25: lines.append('Apresentados 25 registos.')
    elif r: lines.append('RDW — campanhas: '+LABELS.get(r.get('status'),'não apurado')+'.')
    if lines: lines.append('Cobertura parcial, específica da matrícula neerlandesa. Não certifica ausência de problemas.')
    return '\n'.join(lines)


def catalogue_path():
    return Path(os.getenv('CARBOT_RECALL_CATALOGUE',str(Path(database.DB_NAME).parent/'rappelconso_catalogue.json')))


def refresh_catalogue():
    """Independent public dataset, never send a vehicle identifier or provider fields."""
    if not flag('CONNECTORS_ALLOW_EXTERNAL','1'): raise SourceError('disabled')
    fields='numero_fiche,date_publication,marque_produit,modeles_ou_references,motif_rappel,risques_encourus,conduites_a_tenir_par_le_consommateur,identification_produits'
    rows=[]; total=None
    for offset in range(0,10000,100):
        body=obj(request_json('GET',RECALL_URL,params={'select':fields,'where':'sous_categorie_produit = "automobiles, motos, scooters"','order_by':'date_publication desc, numero_fiche desc','limit':100,'offset':offset}))
        page=body.get('results'); count=integer(body.get('total_count'),10000)
        if not isinstance(page,list) or count is None or (total is not None and count!=total): raise SourceError('invalid_response')
        total=count; rows.extend(x for x in page if isinstance(x,dict))
        if len(rows)>=total: break
        if len(page)<100: raise SourceError('invalid_response')
    if total is None or total==0 or len(rows)<total: raise SourceError('invalid_response')
    path=catalogue_path(); path.parent.mkdir(parents=True,exist_ok=True)
    import tempfile
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as out:
        tmp=Path(out.name)
        json.dump({'downloaded':date.today().isoformat(),'records':rows},out,ensure_ascii=False)
    try: os.replace(tmp,path)
    finally: tmp.unlink(missing_ok=True)
    return len(rows)


def words(s):
    return re.findall(r'[a-z0-9]+',unicodedata.normalize('NFKD',str(s).casefold()).encode('ascii','ignore').decode())


def phrase(needle,hay):
    a=words(needle); b=words(hay)
    return bool(a) and any(b[i:i+len(a)]==a for i in range(len(b)-len(a)+1))


def production_window(scope):
    text = ' '.join(words(scope))
    found = re.findall(
        r'\b(?:dates? de (?:production|fabrication)|periode de (?:production|fabrication)|'
        r'fabriques? entre|produits? entre|fabricados entre) (?:du |de |entre )?'
        r'(\d{1,2} \d{1,2} \d{4}|\d{4} \d{2} \d{2}) (?:au|et|a|e) '
        r'(\d{1,2} \d{1,2} \d{4}|\d{4} \d{2} \d{2})\b', text)
    if len(found) != 1:
        return None
    try:
        start, end = (datetime.strptime(raw, '%Y %m %d' if len(raw.split()[0]) == 4 else '%d %m %Y').date()
                      for raw in found[0])
    except ValueError:
        return None
    return (start, end) if start <= end else None


def recall_candidates(make, model, *, production_date=None, first_registration=None, generation=None):
    if not make or not model: return {'status':'no_identity'}
    try:
        path=catalogue_path()
        if path.stat().st_size>30_000_000: return {'status':'invalid_response'}
        data=obj(json.loads(path.read_text(encoding='utf-8'))); stamp=day(data.get('downloaded'))
        if not stamp or not isinstance(data.get('records'),list): return {'status':'invalid_response'}
    except FileNotFoundError: return {'status':'not_configured'}
    except (OSError,ValueError): return {'status':'unavailable'}
    found=[]; seen=set(); excluded=period_matches=0
    produced = day(production_date)
    first = day(first_registration)
    if produced and first and produced > first:
        produced = first = None
    for row in data['records']:
        if not isinstance(row,dict) or not phrase(make,row.get('marque_produit','')) or not phrase(model,row.get('modeles_ou_references','')): continue
        number=clean(row.get('numero_fiche'),70)
        if not number or number in seen: continue
        seen.add(number)
        scope = row.get('identification_produits') or ''
        window = production_window(scope)
        if not window:
            model_lines = str(row.get('modeles_ou_references') or '').splitlines()
            options = {window for line in model_lines if phrase(model, line)
                       and (window := production_window(line))}
            window = next(iter(options)) if len(options) == 1 else None
        named_generation = re.fullmatch(r'[^\n]{0,150}\bg[ée]n[ée]ration\s*[:=]\s*([A-Za-z0-9-]{1,12})\s*',
                                       str(row.get('modeles_ou_references', '')), re.I)
        if named_generation and generation and not phrase(generation, named_generation[1]):
            excluded += 1
            continue
        if window:
            start, end = (value.isoformat() for value in window)
            if (produced and not start <= produced <= end) or (first and first < start):
                excluded += 1
                continue
            if produced:
                period_matches += 1
        item = {'id':number,'date':day(row.get('date_publication')),
                'reason':clean(row.get('motif_rappel'),450),'risk':clean(row.get('risques_encourus'),160),
                'action':clean(row.get('conduites_a_tenir_par_le_consommateur'),300),'scope':clean(scope,220)}
        if window:
            item['production_period'] = (start, end)
        found.append(item)
    return {'status':'ok','records':found[:20],'total':len(found),'consulted':stamp,
            'excluded':excluded,'period_matches':period_matches,
            'stale':(date.today()-date.fromisoformat(stamp)).days>7}


def independent_vin(kind, identifier, vehicle, events, provider=None):
    """Use only a VIN supplied independently. Contradictions block external calls."""
    if kind=='VIN': return vin_value(identifier),False
    candidates=set()
    linked=vin_value(obj(vehicle).get('independent_vin_v5'))
    if linked: candidates.add(linked)
    plate=identifier.replace('-','').upper()
    for ev in events:
        if ev.get('identity_conflict'): continue
        v=vin_value(ev.get('vin')); p=str(ev.get('plate') or '').replace('-','').replace(' ','').upper()
        if v and p==plate: candidates.add(v)
    remote=vin_value(obj(obj(provider).get('fields')).get('vin'))
    if len(candidates)>1 or (remote and candidates and remote not in candidates): return None,True
    if candidates: return next(iter(candidates)),False
    return None,False


def collect(vin, make, model, *, owner=False, conflict=False):
    status = ('identity_conflict' if conflict else 'no_identity' if not vin else
              'unauthorized' if not owner else 'disabled')
    result = {'recalls': recall_candidates(make, model),
              **{name: {'status': status} for name in ('auction', 'mot', 'vin_web', 'vpic')}}
    if not conflict and vin and owner and flag('CONNECTORS_ALLOW_EXTERNAL', '1'):
        from concurrent.futures import ThreadPoolExecutor
        import vin_international
        import purchase_intel
        with ThreadPoolExecutor(max_workers=4) as pool:
            sources=[('auction',auction_lookup),('mot',mot_lookup),('vin_web',vin_international.lookup)]
            if purchase_intel.flag('CARBOT_VIN_DECODE'): sources.append(('vpic',purchase_intel.decode))
            jobs={name:pool.submit(fn,vin) for name,fn in sources}
            for name,future in jobs.items():
                try: result[name]=future.result()
                except Exception: result[name]={'status':'unavailable'}
    return result


def mot_events(result,vin,kind="VIN"):
    return [{'date':t['date'],'mileage':t['km'],'mileage_kind':'odometer','unit':'km','vin':vin,'source':'DVSA MOT','verified':kind=='VIN' and obj(result.get('mot')).get('vin_echo') is True,'method':'API DVSA'} for t in obj(result.get('mot')).get('tests',[]) if t['km'] is not None and vin]


# A document is not authenticated merely because it has been OCR'd. These are
# candidates, linked only if explicit identifiers agree and the user confirms.
DOC_TYPES={
    'Sinistro':r'\bsinistro(?:s)?\b', 'Colisão':r'\bcolis[aã]o\b|\bacidente(?:s)?\b',
    'Perda total':r'\bperda total\b', 'Danos estruturais':r'\bdanos estruturais\b|\bdanos (?:no|do) chassis\b',
    'Furto':r'\b(?:furto|roubo)\b', 'Seguro':r'\bap[oó]lice\b|\bcertificado de seguro\b',
    'Reparação':r'\brepara[cç][aã]o\b', 'Manutenção':r'\b(?:revis[aã]o|manuten[cç][aã]o)\b',
    'Inspeção':r'\binspe[cç][aã]o\b|\bIPO\b', 'Leilão':r'\bleil[aã]o\b',
}


def document_candidates(text,kind,identifier):
    from analyzer import VIN_LABEL, PLATE_LABEL
    raw=str(text or '')[:400000]
    vins={vin_value(m.group(1)) for m in VIN_LABEL.finditer(raw)}-{None}
    plates={re.sub(r'[ -]','',m.group(1)).upper() for m in PLATE_LABEL.finditer(raw)}
    # Standard DUA field labels A (registration) and E (VIN), only on their own lines.
    for match in re.finditer(r'(?im)^\s*E[.) :]+([A-HJ-NPR-Z0-9]{17})\s*$',raw):
        v=vin_value(match.group(1))
        if v: vins.add(v)
    for match in re.finditer(r'(?im)^\s*A[.) :]+([A-Z0-9]{2}[ -]?[A-Z0-9]{2}[ -]?[A-Z0-9]{2})\s*$',raw):
        plates.add(re.sub(r'[ -]','',match.group(1)).upper())
    matches=(vins=={identifier} if kind=='VIN' else plates=={identifier.replace('-','')})
    if not matches or len(vins)>1 or len(plates)>1: return {'mentions':[],'vin':None}
    mentions=[]; seen=set()
    for line in raw.splitlines():
        if len(line)>500: continue
        # Do not classify polarity, severity or whether a mention is a real occurrence.
        for label,regex in DOC_TYPES.items():
            if not re.search(regex,line,re.I): continue
            dates=set()
            for d in re.findall(r'\b\d{4}-\d{2}-\d{2}\b',line):
                if day(d): dates.add(d)
            for d in re.findall(r'\b\d{2}/\d{2}/\d{4}\b',line):
                try:
                    v=datetime.strptime(d,'%d/%m/%Y').date().isoformat()
                    if day(v): dates.add(v)
                except ValueError: pass
            stamp=next(iter(dates)) if len(dates)==1 else None
            fingerprint=(label,stamp)
            if fingerprint not in seen and len(mentions)<25:
                seen.add(fingerprint); mentions.append({'label':label,'date':stamp})
    return {'mentions':mentions,'vin':next(iter(vins),None) if kind=='PLATE' else None}


def document_lines(events):
    out=[]
    for ev in events:
        typ=str(ev.get('event_type') or ev.get('type') or '')
        if typ.startswith('Menção documental: '):
            label=typ.removeprefix('Menção documental: ')
            if label not in DOC_TYPES: continue
            stamp=day(ev.get('event_date') or ev.get('date'))
            out.append(f"• {label} · {stamp or 'data não apurada'} · {clean(ev.get('source'),90)}")
    if out: return ['Menções em documentos fornecidos (não verificadas; podem incluir negações, condições contratuais ou informação genérica). Não são contagem de acidentes.']+out[-25:]
    return []


LABELS={'not_configured':'não consultado','no_identity':'sem VIN independente','not_found':'sem registo devolvido','limit':'limite de consultas','unauthorized':'acesso indisponível','unavailable':'fonte indisponível','identity_conflict':'identidade divergente','invalid_response':'resposta não validada','disabled':'desativado'}


def defect_category(defect):
    defect = obj(defect)
    typ = clean(defect.get('type'),40).upper()
    if defect.get('dangerous') is True or typ == 'DANGEROUS': return 'PERIGOSO'
    return {'MAJOR':'GRAVE','MINOR':'LIGEIRO','ADVISORY':'OBSERVAÇÃO'}.get(typ, 'NÃO CLASSIFICADO')


def mot_summary(mot):
    mot = obj(mot)
    if mot.get('status') != 'ok': return None
    tests = arr(mot.get('tests'))
    defects = [d for t in tests for d in arr(t.get('defects'))]
    return {'tests':len(tests), 'failed':sum(t.get('result') == 'FAILED' for t in tests),
            'passed':sum(t.get('result') == 'PASSED' for t in tests),
            'readings':sum(t.get('km') is not None for t in tests),
            'defects':len(defects), 'dangerous':sum(defect_category(d)=='PERIGOSO' for d in defects),
            'major':sum(defect_category(d)=='GRAVE' for d in defects),
            'partial':bool(mot.get('truncated'))}


def history_lines(data):
    lines=[]; auction=obj(data.get('auction')); mot=obj(data.get('mot'))
    if auction.get('status')=='ok':
        lines.append(f"Leilões — Apibara (Copart/IAAI), consulta {auction['consulted']}; arquivo parcial.")
        for lot in auction['lots'][:15]:
            lines.append(f"• {lot['date'] or 'Data não apurada'} · {lot['platform']} · lote {lot['lot'] or 'N/D'}")
            for key,label in [('damage','Dano principal'),('secondary','Dano secundário'),('loss','Tipo de perda declarado'),('title','Documento do lote'),('location','Local'),('outcome','Estado')]:
                if lot[key]: lines.append(f"  {label}: {lot[key]}")
            if lot['km'] is not None: lines.append(f"  Odómetro indicado no lote: {lot['km']:,} km (não verificado; data da leitura não confirmada)".replace(',',' '))
            if lot['price_usd'] is not None: lines.append(f"  Preço de venda indicado: {lot['price_usd']:,} USD".replace(',',' '))
            if lot['photos']: lines.append(f"  Fotografias indicadas pelo arquivo: {lot['photos']}")
        for sale in auction['sales'][:15]:
            lines.append(f"• {sale['date']} · {sale['platform']} · {sale['status']}"+(f" · valor indicado: {sale['price']} (moeda não confirmada)" if sale['price'] is not None else ''))
        lines.append('Danos declarados em leilão não equivalem a acidente ou perda total confirmados pela seguradora.')
    else: lines.append('Leilões: '+LABELS.get(auction.get('status'),'não apurado')+'.')
    if mot.get('status')=='ok':
        tests=mot['tests']; stats=mot_summary(mot); lines.append(f"Inspeções britânicas — DVSA MOT, consulta {mot['consulted']}: {len(tests)} testes, {stats['failed']} reprovações.")
        lines.append(f"Aprovações: {stats['passed']} · Leituras: {stats['readings']} · Defeitos/observações: {stats['defects']} · Graves: {stats['major']} · Perigosos: {stats['dangerous']}.")
        if stats['partial']: lines.append('Contagens limitadas aos registos processados.')
        lines.append('Matrícula UK devolvida: '+mot['registration']+' · '+mot.get('make','')+' '+mot.get('model',''))
        if mot.get('lookup_kind') == 'registration': lines.append('Consulta pela matrícula britânica; VIN não confirmado independentemente.')
        elif not mot.get('vin_echo'): lines.append('Consulta pelo VIN fornecido; VIN não repetido na resposta.')
        for t in tests[-20:]:
            lines.append(f"• {t['date']} · {'Aprovado' if t['result']=='PASSED' else 'Reprovado'}"+(f" · {t['km']:,} km".replace(',',' ') if t['km'] is not None else ''))
            for d in t['defects'][:10]: lines.append('  '+defect_category(d)+' ['+d['type']+']: '+d['text'])
            if len(t['defects'])>10: lines.append('  Outros defeitos não apresentados neste teste.')
        if len(tests)>20 or mot.get('truncated'): lines.append('Apresentados os 20 testes mais recentes; histórico apresentado parcialmente.')
    else: lines.append('Inspeções britânicas: '+LABELS.get(mot.get('status'),'não apurado')+'.')
    lines.extend(data.get('documents',[]))
    lines.append('Sinistros de seguradoras, furtos, perda total oficial e encargos: não apurados. Não verificados automaticamente.')
    return lines


def coverage(data):
    data=obj(data); a=obj(data.get('auction')); m=obj(data.get('mot')); r=obj(data.get('recalls'))
    return [('Leilões / danos', f"{len(a.get('lots',[]))} lotes" if a.get('status')=='ok' else LABELS.get(a.get('status'),'Não apurado')),
            ('Inspeções UK',f"{len(m.get('tests',[]))} testes" if m.get('status')=='ok' else LABELS.get(m.get('status'),'Não apurado')),
            ('Campanhas FR',f"{r.get('total',0)} candidatas" if r.get('status')=='ok' else LABELS.get(r.get('status'),'Não apurado')),
            ('Sinistros / furtos / encargos','Não apurados')]


def recall_lines(data):
    r=obj(data.get('recalls'))
    if r.get('status')!='ok': return ['RappelConso (França): '+LABELS.get(r.get('status'),'não apurado')+'.']
    lines=[f"RappelConso — DGCCRF, catálogo de {r['consulted']}: {r['total']} correspondências textuais marca/modelo; ano, produção e VIN não confirmados. Descrições no idioma da fonte."]
    if r.get('stale'): lines.append('Catálogo desatualizado (mais de 7 dias).')
    for item in r['records']:
        lines.append(f"• {item['date'] or 'Data não apurada'} · {item['id']} · {item['reason'] or item['risk']}")
        if item['scope']: lines.append('  Âmbito: '+item['scope'])
        if item['action']: lines.append('  Medida indicada: '+item['action'])
    if r['total']>len(r['records']): lines.append('Lista parcial (20 campanhas apresentadas).')
    if not r['total']: lines.append('Sem correspondências no catálogo; não demonstra ausência de campanhas.')
    return lines

if __name__=='__main__':
    import sys
    if sys.argv[1:]==['refresh']:
        try: print(f'CATALOGO OK: {refresh_catalogue()} registos')
        except SourceError as exc: print('CATALOGO INDISPONIVEL: '+exc.status); sys.exit(1)
    else: sys.exit('Uso: python history_sources.py refresh')
