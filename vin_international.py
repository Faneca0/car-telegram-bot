"""Free-only public VIN search. Caller must supply an independently sourced VIN.
No provider VIN forwarding, raw web content in reports, or inferred accident records.
"""
import logging
import os
import re
from datetime import date
from urllib.parse import urlsplit
import requests
import vehicle_photos as vp

VIN = re.compile(r'[A-HJ-NPR-Z0-9]{17}', re.ASCII)
VIN_TOKEN = re.compile(r'(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])', re.ASCII)
LABEL = re.compile(r'(?<!\w)(?:VIN|chassis number|vehicle identification number|número de chassis|Fahrgestellnummer)\s*[:=]\s*([A-HJ-NPR-Z0-9]{17})(?![A-Z0-9])', re.I | re.ASCII)
DOMAINS = {'copart.com':'Leilão','copart.co.uk':'Leilão','iaai.com':'Leilão','iaai.ca':'Leilão','mobile.de':'Anúncio','autoscout24.com':'Anúncio','autoscout24.de':'Anúncio','autoscout24.fr':'Anúncio','autoscout24.it':'Anúncio','autoscout24.es':'Anúncio','autotrader.co.uk':'Anúncio','standvirtual.com':'Anúncio','olx.pt':'Anúncio','custojusto.pt':'Anúncio'}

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
        content=item.get('raw_content') or item.get('content')
        if not isinstance(content,str) or len(content)>100000: continue
        for block in re.split(r'\n\s*\n|\.{3}|…',content):
            if len(block)>1200: continue
            if {m.upper() for m in LABEL.findall(block)}!={vin}: continue
            if set(VIN_TOKEN.findall(block.upper()))!={vin}: continue
            # Do not infer a historical event from search title or generic marketing.
            if re.search(r'\b(?:example|sample|exemplo|beispiel|comparison|comparação|not the vehicle)\b',block,re.I): continue
            km=re.findall(r'(?<!\w)(?:odometer|mileage|kilometragem|kilometerstand)\s*[:=]\s*(\d{1,7}|\d{1,3}(?:[ ,.\u00a0]\d{3}){1,2})\s*(km|mi|miles)\b',block,re.I)
            readings=set()
            for n,unit in km:
                n=int(re.sub(r'\D','',n)); n=round(n*1.609344) if unit.lower()!='km' else n
                if 0<=n<=10_000_000: readings.add(n)
            lot=re.findall(r'\b(?:lot(?: number| no\.?)?|lote)\s*[:=]\s*(\d{5,12})(?!\d)',block,re.I)
            record={'category':kind,'url':url}
            if len(readings)==1: record['km']=next(iter(readings))
            if kind=='Leilão' and len(set(lot))==1: record['lot']=lot[0]
            # Do not add a section for an empty mention alone. Keep actual values.
            if 'km' not in record and 'lot' not in record: continue
            dedup=(kind, record.get('lot'), record.get('km'))
            if dedup not in seen:
                records.append(record); seen.add(dedup)
            break
        if len(records)>=6: break
    return records

def lookup(vin):
    if not isinstance(vin,str) or not VIN.fullmatch(vin): return {'status':'no_identity','records':[]}
    if not vp.enabled(): return {'status':'disabled','records':[]}
    if not vp.reserve_credit(): return {'status':'quota','records':[]}
    try:
        with requests.Session() as session:
            session.trust_env=False
            r=session.post('https://api.tavily.com/search',headers={'Authorization':'Bearer '+os.environ['TAVILY_API_KEY'].strip()},json={'query':f'"{vin}"','topic':'general','search_depth':'basic','auto_parameters':False,'max_results':12,'include_domains':list(DOMAINS),'include_answer':False,'include_images':False,'include_raw_content':'text','include_usage':True,'safe_search':True},timeout=(6,18),allow_redirects=False)
            if r.status_code!=200: return {'status':{401:'auth',403:'auth',429:'rate',432:'quota',433:'quota'}.get(r.status_code,'unavailable'),'records':[]}
            data=r.json()
            if not isinstance(data,dict) or not isinstance(data.get('results'),list) or (data.get('usage') or {}).get('credits',1)!=1: return {'status':'unavailable','records':[]}
            records=extract(data,vin)
            logging.getLogger(__name__).info('Pesquisa internacional VIN: registos=%d',len(records))
            return {'status':'ok','records':records}
    except (requests.RequestException,ValueError,TypeError,AttributeError): return {'status':'unavailable','records':[]}
