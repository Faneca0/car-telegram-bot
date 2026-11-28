"""MyCarPlate anonymous free lookup, only for the private owner.
No API key, paid fallback, raw logging or persistent provider data.
Quota metadata contains only UTC counters, never vehicle identifiers.
"""
import json
import math
import logging
import os
import re
import time
import sqlite3
from contextlib import closing
from datetime import datetime, timezone, date
import requests
import database

SOURCE = 'MyCarPlate'
URL = 'https://mycarplate.online/api/v1/vehicle'
PLATE = re.compile(r'(?:[A-Z]{2}[0-9]{2}[A-Z]{2}|[0-9]{2}[A-Z]{2}[0-9]{2}|[0-9]{4}[A-Z]{2}|[A-Z]{2}[0-9]{4})', re.ASCII)
UNKNOWN = {'', 'null', 'none', 'n/d', 'unknown', 'n/a', '-', 'not available', 'not specified', 'não apurado', 'não encontrado', 'desconhecido', 'desconhecida', 'não disponível', 'n/d', 'undefined'}


def enabled():
    return os.getenv('MYCARPLATE_PERSONAL_USE', '0') == '1' and os.getenv('CONNECTORS_ALLOW_EXTERNAL','1').lower() in {'1','yes','true','on'}


def compact(value):
    return re.sub(r'[- ]', '', str(value or '').upper())


def text(value, limit=100):
    if type(value) not in (str, int, float): return None
    value = ' '.join(str(value).split())
    return value[:limit] if value.casefold() not in UNKNOWN else None


def integer(value, lo, hi):
    if type(value) is str and re.fullmatch(r'[0-9]{1,10}',value): value=int(value)
    return value if type(value) is int and lo<=value<=hi else None


def numeric_power(value):
    # Documented numeric field: preserve legitimate fractional kW, never round into a different value.
    if isinstance(value,str) and re.fullmatch(r'\d{1,4}(?:[.,]\d{1,3})?',value):
        value=float(value.replace(',','.'))
    if type(value) in (int,float) and math.isfinite(value) and 1<=value<=3000:
        return int(value) if value==int(value) else value
    return None


def version_options(value):
    # Only explicit strings; never infer an exact version from a list.
    if not isinstance(value,list): return None
    options=list(dict.fromkeys(v for x in value[:20] if (v:=text(x,80))))
    return options[:8] or None


def measured(value, unit, lo, hi):
    # Some documented numeric fields are strings with units.
    if isinstance(value, str):
        match=re.fullmatch(r'\s*(\d{1,10})\s*(?:'+unit+r')?\s*',value,re.I)
        if not match: return None
        value=match.group(1)
    return integer(value,lo,hi)


def future_day(value):
    try:
        parsed=date.fromisoformat(value)
        return parsed.isoformat() if 1900<=parsed.year<=2100 else None
    except (TypeError,ValueError): return None


def day(value):
    try:
        parsed=date.fromisoformat(value)
        return parsed.isoformat() if parsed<=date.today() else None
    except (TypeError,ValueError): return None


def normalize(data, plate):
    if not isinstance(data,dict) or compact(data.get('plate'))!=plate or data.get('country')!='PT' or data.get('alternatives'):
        raise ValueError('Identidade não coincide ou resposta ambígua.')
    inferred=data.get('inferredFields') or []
    if not isinstance(inferred,list): raise ValueError('Metadados inválidos.')
    def get(key): return None if key in inferred else data.get(key)
    make, model=text(get('make')),text(get('model'))
    if not make or not model: raise ValueError('Identificação insuficiente.')
    year=integer(get('year'),1900,date.today().year+1)
    registration=day(get('firstRegistration'))
    vin=text(get('vin'))
    if not vin or not re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}',vin.upper(),re.ASCII): vin=None
    capacity=measured(get('engineSize'),r'cc|cm³|cm3',1,20000)
    fuel=text(get('fuelType'))
    power=integer(get('horsePower'),1,3000)
    version=text(get('version')) if not data.get('versionOptions') else None
    engine=' · '.join(str(x) for x in [version, f'{capacity} cm³' if capacity else None, fuel, f'{power} hp' if power else None] if x)
    fields={'make':make,'model':model,'year':year,'engine':engine or None,'version':version,'fuel':fuel,'power_hp':power,'power_kw':numeric_power(get('powerKw')),'engine_size':capacity,'engine_code':text(get('engineCode')),'first_registration':registration,'color':text(get('color')),'transmission':text(get('transmission')),'co2':measured(get('co2Emissions'),r'g/km',0,2000),'vin':vin.upper() if vin else None,'reported_km':integer(get('mileage'),0,10_000_000)}
    fields.update({
        'drive_type': text(get('driveType')),
        'version_options': version_options(get('versionOptions')),
        'doors': integer(get('doors'),1,8) if not data.get('doorsOptions') else None,
        'body_class': text(get('bodyClass')),
        'weight': measured(get('weight'),r'kg',1,100000),
        'emission_class': text(get('emissionClass')),
        'mot_status': get('motStatus') if get('motStatus') in ('Valid','NotValid') else None,
        'mot_expiry': future_day(get('motExpiryDate')),
    })
    fields={k:v for k,v in fields.items() if v is not None}
    market=None; p=data.get('priceEstimate')
    if isinstance(p,dict) and p.get('currency')=='EUR' and p.get('market')=='PT':
        low=p.get('low'); high=p.get('high')
        a=integer(low.get('price'),1,10_000_000) if isinstance(low,dict) else None
        b=integer(p.get('median'),1,10_000_000)
        c=integer(high.get('price'),1,10_000_000) if isinstance(high,dict) else None
        count=integer(p.get('sampleSize'),1,10_000_000)
        if all(v is not None for v in (a,b,c,count)) and a<=b<=c:
            market={'low':a,'median':b,'high':c,'comps':count,'as_of':text(p.get('asOf'),40),'basis':text(p.get('basis'),100)}
    return {'status':'ok','fields':fields,'market':market,'inferred_omitted':bool(inferred)}


def _reserve(now):
    """Conservative: count every attempt, even failures; persist across restarts."""
    utc=datetime.fromtimestamp(now,timezone.utc)
    d,m=utc.strftime('%Y-%m-%d'),utc.strftime('%Y-%m')
    with closing(sqlite3.connect(database.DB_NAME,timeout=10,isolation_level=None)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('CREATE TABLE IF NOT EXISTS mycarplate_quota (id INTEGER PRIMARY KEY CHECK(id=1), day TEXT, month TEXT, daily INTEGER, monthly INTEGER, next_request REAL)')
        row=conn.execute('SELECT day,month,daily,monthly,next_request FROM mycarplate_quota WHERE id=1').fetchone()
        daily=row[2] if row and row[0]==d else 0
        monthly=row[3] if row and row[1]==m else 0
        if daily>=25 or monthly>=100 or (row and now<row[4]): return False
        conn.execute('INSERT OR REPLACE INTO mycarplate_quota VALUES(1,?,?,?,?,?)',(d,m,daily+1,monthly+1,now+65))
        return True


def _defer(seconds):
    with closing(sqlite3.connect(database.DB_NAME,timeout=10)) as conn, conn:
        conn.execute('UPDATE mycarplate_quota SET next_request=MAX(next_request,?) WHERE id=1',(time.time()+min(max(seconds,65),2678400),))


def quota_status(now=None):
    """Read-only explanation of a local limit; no credentials or identifiers."""
    now=time.time() if now is None else now
    utc=datetime.fromtimestamp(now,timezone.utc)
    out={'status':'limit','limit_reason':'local_limit'}
    try:
        with closing(sqlite3.connect(database.DB_NAME,timeout=5)) as conn:
            row=conn.execute('SELECT day,month,daily,monthly,next_request FROM mycarplate_quota WHERE id=1').fetchone()
        if row:
            if row[1]==utc.strftime('%Y-%m') and row[3]>=100: out['limit_reason']='monthly'
            elif row[0]==utc.strftime('%Y-%m-%d') and row[2]>=25: out['limit_reason']='daily'
            elif now<row[4]:
                out.update(limit_reason='cooldown',retry_after=math.ceil(row[4]-now))
    except sqlite3.Error: pass
    return out


def lookup(identifier):
    plate=compact(identifier)
    if not enabled(): return {'status':'disabled'}
    if not PLATE.fullmatch(plate): return {'status':'invalid'}
    try:
        if not _reserve(time.time()): return quota_status()
        with requests.Session() as session:
            session.trust_env=False
            with session.get(URL,params={'plate':plate,'country':'PT','withVin':'true','marketPrice':'true'},headers={'Accept':'application/json'},timeout=(5,45),stream=True,allow_redirects=False) as r:
                if r.status_code==429:
                    retry=integer(r.headers.get('Retry-After'),1,2678400)
                    _defer(retry if retry else 3600)
                    return {'status':'limit','limit_reason':'remote_limit'}
                if r.status_code==404: return {'status':'not_found'}
                if r.status_code!=200: return {'status':'unavailable'}
                raw=bytearray()
                for chunk in r.iter_content(16384):
                    raw.extend(chunk)
                    if len(raw)>512000: return {'status':'invalid_response'}
                body=json.loads(raw)
        if not isinstance(body,dict) or body.get('success') is not True: return {'status':'invalid_response'}
        result=normalize(body.get('data'),plate)
        logging.getLogger(__name__).info('MyCarPlate campos recebidos=%s normalizados=%s', sorted(k for k,v in body['data'].items() if v is not None and v!=''), sorted(result['fields']))
        return result
    except (requests.RequestException,sqlite3.Error,ValueError,TypeError,OverflowError):
        return {'status':'unavailable'}


STATUS={'ok':'Identificação recebida do fornecedor; confirma no DUA.','disabled':'Consulta MyCarPlate não ativada.','limit':'Limite gratuito atingido ou intervalo mínimo entre pedidos.','not_found':'Matrícula não encontrada nesta fonte.','invalid':'Matrícula inválida.','invalid_response':'Resposta inválida ou incompleta.','unavailable':'Fonte indisponível ou resposta não validada.'}
