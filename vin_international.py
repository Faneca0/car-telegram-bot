"""Free-only public VIN search. Caller must supply an independently sourced VIN.
No provider VIN forwarding, raw web content in reports, or inferred accident records.
"""
import logging
import os
import re
from datetime import date
from urllib.parse import urlsplit, urlunsplit
import requests
import vehicle_photos as vp
import research_plan
from research_metrics import credited
from country_router import european_domains

VIN = re.compile(r'[A-HJ-NPR-Z0-9]{17}', re.ASCII)
VIN_TOKEN = re.compile(r'(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])', re.I | re.ASCII)
LABEL = re.compile(r'(?<!\w)(?:VIN|chassis number|vehicle identification number|número de chassis|Fahrgestellnummer|numéro de châssis|numero de chassis|numéro VIN|número de bastidor|numero de bastidor|numero di telaio|chassisnummer)\s*[:=]\s*([A-HJ-NPR-Z0-9]{17})(?![A-Z0-9])', re.I | re.ASCII)
DOMAINS = {
    **european_domains(),
    'copart.com': 'Leilão', 'copart.co.uk': 'Leilão',
    'iaai.com': 'Leilão', 'iaai.ca': 'Leilão',
    'autoscout24.com': 'Anúncio', 'autotrader.co.uk': 'Anúncio',
}

def category(url):
    try:
        u=vp.public_url(url); host=u.hostname.lower()
    except (ValueError,TypeError,AttributeError): return None
    return next((kind for domain,kind in DOMAINS.items() if host==domain or host.endswith('.'+domain)),None)

def extract(payload, vin):
    """Only explicit exact VIN in one short block on a known vehicle site.
    These are public mentions, not proof of sale, accident or physical identity.
    """
    if not isinstance(vin,str) or not VIN.fullmatch(vin): return []
    records=[]; seen=set()
    for item in (payload.get('results') or [])[:12]:
        if not isinstance(item,dict): continue
        url=item.get('url'); kind=category(url)
        if not kind: continue
        # No listing search pages or bare home pages treated as vehicle records.
        u=urlsplit(url)
        if u.path in ('','/') or re.search(r'/(?:search|recherche|suche|pesquisa|results)(?:/|$)',u.path,re.I): continue
        if kind=='Leilão' and not re.search(r'/(?:lot|VehicleDetail|vehicle|vehicles)/[^/]+',u.path,re.I): continue
        content=item.get('raw_content') or item.get('content')
        if not isinstance(content,str) or len(content)>100000: continue
        for block in re.split(r'\n\s*\n|\.{3}|…',content):
            if len(block)>1200: continue
            labels = list(LABEL.finditer(block))
            if {match.group(1).upper() for match in labels} != {vin}:
                continue
            # The German label itself has 17 VIN-compatible letters.
            tokens = {token.group().upper() for token in VIN_TOKEN.finditer(block)
                      if not any(label.start() <= token.start() < label.start(1) for label in labels)}
            if tokens != {vin}:
                continue
            # Do not infer a historical event from search title or generic marketing.
            if re.search(r'\b(?:example|sample|exemplo|beispiel|comparison|comparação|not the vehicle|not this vehicle|other vehicle|outro veículo|not actual|not available|unverified example|não corresponde|exemplo)\b',block,re.I): continue
            km=re.findall(r'(?<!\w)(?:odometer|mileage|quilometragem|kilometragem|kilometerstand|kilométrage|kilometraje|chilometraggio)\s*[:=]\s*(\d{1,3}(?:[ ,.\u00a0]\d{3}){1,2}|\d{1,7})\s*(km|mi|miles)\b',block,re.I)
            readings=set()
            for n,unit in km:
                n=int(re.sub(r'\D','',n)); n=round(n*1.609344) if unit.lower()!='km' else n
                if 0<=n<=10_000_000: readings.add(n)
            lot=re.findall(r'\b(?:lot(?: number| no\.?)?|lote)\s*[:=]\s*(\d{5,12})(?!\d)',block,re.I)
            record={'category':kind,'url':urlunsplit(('https', u.netloc, u.path, '', ''))}
            if len(readings)==1: record['km']=next(iter(readings))
            if kind=='Leilão' and len(set(lot))==1: record['lot']=lot[0]
            # Explicit publication/auction date only, not the search or model year.
            dates=set()
            for raw in re.findall(r'(?<!\w)(?:publication date|listed on|auction date|sale date|publicado em|data do leilão|date de publication|veröffentlichungsdatum|fecha de publicación|publicatiedatum)\s*[:=]\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})(?!\d)',block,re.I):
                try:
                    # International slash dates can be ambiguous; accept ISO only.
                    if '/' in raw: continue
                    d=date.fromisoformat(raw)
                    if date(1981,1,1)<=d<=date.today(): dates.add(d.isoformat())
                except ValueError: pass
            if len(dates)==1: record['date']=next(iter(dates))
            if kind=='Anúncio' and not re.search(r'\b(?:finance|monthly|mensal|financiamento|from|desde|financement|mensualité|par mois|finanzierung|monatlich|financiación|mensual|per maand|financiering)\b',block,re.I):
                prices={int(re.sub(r'\D','',n)) for n in re.findall(r'(?<!\w)(?:price|preço|preis|prix|precio|prezzo|prijs)\s*[:=]\s*(\d{1,3}(?:[ ,.\u00a0]\d{3}){1,2}|\d{1,7})\s*(?:€|EUR)(?!\w)',block,re.I)}
                if len(prices)==1 and 100<=next(iter(prices))<=10_000_000: record['price_eur']=next(iter(prices))
            # Explicit, narrowly enumerated auction damage labels, never implied by the listing.
            if kind=='Leilão':
                damage_map={'front end':'Frontal','rear end':'Traseiro','side':'Lateral','hail':'Granizo','flood':'Inundação','water/flood':'Inundação','rollover':'Capotamento','all over':'Generalizado','undercarriage':'Parte inferior','mechanical':'Mecânico','burn':'Incêndio'}
                damage={damage_map[m.casefold()] for m in re.findall(r'(?<!\w)(?:primary damage|dano principal)\s*[:=]\s*('+ '|'.join(re.escape(k) for k in damage_map) +r')(?=\s*(?:[;\n.]|$))',block,re.I)}
                if len(damage)==1: record['damage']=next(iter(damage))
            # A date or VIN mention alone is not useful vehicle history.
            if not any(k in record for k in ('km','lot','price_eur','damage')): continue
            dedup=(kind, record.get('lot'), record.get('km'), record.get('date'),record.get('price_eur'),record.get('damage'))
            if dedup not in seen:
                records.append(record); seen.add(dedup)
            break
        if len(records)>=6: break
    return records

def _search(query, market=None):
    if not vp.reserve_credit():
        return 'quota', None
    payload = {'query':query, 'topic':'general', 'search_depth':'basic',
               'auto_parameters':False, 'max_results':12, 'include_domains':list(DOMAINS),
               'include_answer':False, 'include_images':False, 'include_raw_content':'text',
               'include_usage':True, 'safe_search':True}
    if market:
        payload['country'] = market.lower()
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(
                'https://api.tavily.com/search',
                headers={'Authorization':'Bearer '+os.environ['TAVILY_API_KEY'].strip()},
                json=payload, timeout=(6,18), allow_redirects=False,
            )
            if response.status_code != 200:
                return {401:'auth',403:'auth',429:'rate',432:'quota',433:'quota'}.get(response.status_code,'unavailable'), None
            data = response.json()
            if (not isinstance(data,dict) or not isinstance(data.get('results'),list)
                    or (data.get('usage') or {}).get('credits',1)!=1):
                return 'unavailable', None
            return 'ok', data
    except requests.Timeout:
        return 'timeout', None
    except requests.RequestException:
        return 'communication_error', None
    except (ValueError, TypeError, AttributeError):
        return 'unavailable', None


def lookup(vin):
    if not isinstance(vin,str) or not VIN.fullmatch(vin):
        return {'status':'no_identity','records':[]}
    if not vp.enabled():
        return {'status': vp.configuration_status(), 'records': []}
    status, data = _search(f'"{vin}"')
    attempts = [{'source': 'Pesquisa internacional', 'status': status, 'credits': credited(data)}]
    if status != 'ok':
        return {'status': status, 'records': [], 'attempts': attempts}
    records = extract(data, vin)
    try:
        extra = min(3, max(0, int(os.getenv('CARBOT_VIN_EXTRA_SEARCHES', '0'))))
    except ValueError:
        extra = 0
    if extra and len(records) < 2:
        suffixes = {'.pt':'PT','.fr':'FR','.de':'DE','.be':'BE','.es':'ES',
                    '.it':'IT','.nl':'NL','.uk':'GB'}
        hints = []
        for item in data['results'][:12]:
            if isinstance(item, dict) and category(item.get('url')):
                host = urlsplit(item['url']).hostname
                # A domain controls search order only; it is not vehicle evidence.
                hints.extend(code for suffix, code in suffixes.items() if host.endswith(suffix))
        for code in research_plan.plan(hints, evidence=records)[:extra]:
            country, terms = research_plan.MARKETS[code]
            state, payload = _search(f'"{vin}" {terms}', country)
            attempts.append({'source': country, 'market': code, 'status': state, 'credits': credited(payload)})
            if state != 'ok':
                break
            found = extract(payload, vin)
            attempts[-1]['matched'] = len(found)
            for item in found:
                if item not in records:
                    records.append(item)
            if len(records) >= 6:
                break
    consulted = date.today().isoformat()
    for record in records:
        record['consulted'] = consulted
    logging.getLogger(__name__).info('Pesquisa internacional VIN: registos=%d',len(records))
    status = 'partial' if any(attempt['status'] != 'ok' for attempt in attempts) else 'ok'
    return {'status':status,'records':records[:6], 'consulted':consulted, 'attempts':attempts}
