"""V4.7: Portuguese operating costs; no paid fallback, plate or VIN in requests."""
import os, re, time, json, threading
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import requests

DGEG='https://precoscombustiveis.dgeg.gov.pt/api/PrecoComb/PMD'
FUELS={'petrol':('3201','Gasolina simples 95'), 'diesel':('2101','Gasóleo simples')}
_cache={}
_lock=threading.Lock()

def enabled():
    return os.getenv('CARBOT_PT_COSTS','0')=='1' and os.getenv('CONNECTORS_ALLOW_EXTERNAL','1').lower() in {'1','true','yes','on'}

def fuel_type(value):
    return {'petrol':'petrol','gasoline':'petrol','gasolina':'petrol','diesel':'diesel','gasóleo':'diesel','gasoleo':'diesel'}.get(str(value or '').strip().casefold())

def number(value, lo, hi):
    if isinstance(value,bool) or not isinstance(value,(str,int,float,Decimal)): return None
    try:
        s=str(value).strip().removesuffix('€').strip().replace(',','.')
        x=Decimal(s)
        return x if x.is_finite() and lo<=x<=hi else None
    except (InvalidOperation, ValueError): return None

def money(value):
    return f'{value:,.2f}'.replace(',',' ').replace('.',',')+' €'

def _get(url, params):
    # Fixed endpoints, no credentials, no redirects, bounded response and timeouts.
    with requests.Session() as s:
        s.trust_env=False
        with s.get(url, params=params, headers={'Accept':'application/json','User-Agent':'CarBot/4.7'}, timeout=(4,8), stream=True, allow_redirects=False) as r:
            if r.status_code!=200: raise ValueError('HTTP '+str(r.status_code))
            data=bytearray()
            for chunk in r.iter_content(16384):
                data.extend(chunk)
                if len(data)>512000: raise ValueError('Resposta demasiado grande')
            return json.loads(data)

def _cached(key, loader):
    with _lock:
        now=time.monotonic()
        if key in _cache and _cache[key][0]>now: return _cache[key][1]
        try: result=loader()
        except (requests.RequestException, ValueError, TypeError, KeyError, OverflowError): result=None
        if len(_cache)>=128: _cache.clear()
        _cache[key]=(time.monotonic()+(21600 if result is not None else 600),result)
        return result

def normalize_prices(payload, today=None):
    today=today or date.today()
    if not isinstance(payload,dict) or not isinstance(payload.get('resultado'),list): return None
    if payload.get('status') is False: return None
    valid=[]
    for row in payload['resultado']:
        if not isinstance(row,dict): continue
        raw=row.get('Data'); price=number(row.get('PrecoMedio'),Decimal('0.1'),Decimal('5'))
        if not isinstance(raw,str) or price is None: continue
        try:
            if re.match(r'^\d{4}-\d{2}-\d{2}',raw): day=date.fromisoformat(raw[:10])
            elif re.match(r'^\d{2}/\d{2}/\d{4}',raw):
                d,m,y=map(int,raw[:10].split('/')); day=date(y,m,d)
            else: continue
        except ValueError: continue
        if 0<=(today-day).days<=7: valid.append((day,price,raw))
    if not valid: return None
    latest=max(x[0] for x in valid)
    rows=[x for x in valid if x[0]==latest]
    if len({x[1] for x in rows})!=1: return None
    return {'date':latest.isoformat(),'price':rows[0][1], 'source_date':rows[0][2][:40]}

def fuel_price(fuel):
    if not enabled() or fuel not in FUELS: return None
    today=date.today()
    return _cached(('fuel',fuel,today),lambda: normalize_prices(_get(DGEG,{'idsTiposComb':FUELS[fuel][0],'dataIni':(today-timedelta(days=7)).isoformat(),'dataFim':today.isoformat(),'qtdPorPagina':10,'pagina':1,'orderDesc':1}),today))

def iuc_scenario(fields, tax_year=None):
    """2026 category B scenario (CIUC art. 10). No external transfer.
    Assumes first registration in PT/EU/EEA and no exemptions. Both cycles
    shown if unknown. Not a determination of the actual fiscal category.
    """
    if (tax_year or date.today().year)!=2026 or not isinstance(fields,dict): return None
    fuel=fuel_type(fields.get('fuel')); cc=number(fields.get('engine_size'),1,10000); co2=number(fields.get('co2'),1,1000)
    try: first=date.fromisoformat(fields.get('first_registration',''))
    except (TypeError,ValueError): return None
    if not fuel or cc is None or co2 is None or cc%1 or co2%1 or not date(2007,7,1)<=first<=date.today(): return None
    band=lambda n,limits: sum(n>x for x in limits)
    cc_band=band(cc,(1250,1750,2500))
    base=Decimal(('31.77','63.74','127.35','435.84')[cc_band])
    coeff=Decimal({2007:'1',2008:'1.05',2009:'1.10'}.get(first.year,'1.15'))
    diesel=Decimal(('5.02','10.07','20.12','68.85')[cc_band]) if fuel=='diesel' else Decimal(0)
    result={}
    for cycle,limits in [('NEDC',(120,180,250)),('WLTP',(140,205,260))]:
        b=band(co2,limits); env=Decimal(('65.15','97.63','212.04','363.25')[b]); extra=Decimal(0)
        if first>date(2017,1,1) and b>=2: extra=Decimal(('31.77','63.74')[b-2])
        result[cycle]=((base+env+extra)*coeff+diesel).quantize(Decimal('.01'))
    return result

def cost_lines(vehicle,provider):
    remote=(provider or {}).get('fields',{}) if (provider or {}).get('status')=='ok' else {}
    fuel=fuel_type(remote.get('fuel') if remote else (vehicle or {}).get('fuel'))
    lines=['5. Custos de utilização em Portugal — estimativas','Cenário: 15 000 km/ano; consumos de 5, 6 e 8 L/100 km (não medidos neste veículo).']
    price=fuel_price(fuel) if fuel else None
    if price:
        p=price['price']
        lines.append(f"{FUELS[fuel][1]}: {str(p).replace('.',',')} €/L · média diária DGEG, Portugal Continental · {price['date']} (hora de atualização não indicada pela série diária).")
        for c in (5,6,8):
            annual=Decimal(15000*c)/100*p
            lines.append(f'• {c} L/100 km: {money(annual)} /ano · {money(annual/12)} /mês.')
    else: lines.append('Combustível: sem preço recente verificável ou tipo de combustível não suportado.')
    tax=iuc_scenario(remote or (vehicle or {}))
    if tax is not None:
        lines.append('IUC 2026 (cenário categoria B, primeira matrícula PT/UE/EEE, sem isenções; categoria e ciclo CO₂ a confirmar):')
        lines.append('NEDC: '+money(tax['NEDC'])+'/ano · WLTP: '+money(tax['WLTP'])+'/ano.')
        lines.append('Fonte: Código do IUC, art. 10 e adicional gasóleo; confirmar valor na AT. Não é liquidação oficial.')
    else: lines.append('IUC: não apurado (faltam cilindrada, CO₂, combustível ou data; regime ou ano fiscal não suportado).')
    lines.append('Seguro, manutenção, reparações, portagens e desvalorização não incluídos; não constituem custo total.')
    return lines

def enrich(report, vehicle, provider):
    if not enabled(): return report
    # Never change other sections, even if a remote source fails.
    start=re.search(r'(?m)^5\. Custos de utilização[^\n]*\n',report)
    if not start: return report
    end=re.search(r'(?m)^6\. ',report[start.end():])
    if not end: return report
    at=start.end()+end.start()
    out=report[:start.start()]+'\n'.join(cost_lines(vehicle,provider))+'\n\n'+report[at:]
    remote=(provider or {}).get('fields',{}) if (provider or {}).get('status')=='ok' else {}
    f=fuel_type((remote or (vehicle or {})).get('fuel'))
    checks={'petrol':'• Gasolina: verificar falhas de ignição, fugas e consumo de óleo; confirmar plano de distribuição do código de motor.', 'diesel':'• Gasóleo: verificar injeção, turbo e, se equipado, EGR e filtro de partículas; confirmar plano de distribuição.'}
    marker='7. Verificações antes da compra\n'
    if f in checks and marker in out:
        out=out.replace(marker,marker+'Cuidados por tipo de combustível (não são defeitos conhecidos deste veículo):\n'+checks[f]+'\n',1)
    return out


def electric_scenario(document_rows):
    """Use only the homologated consumption and a locally configured tariff."""
    from document_specs import FIELDS

    label = FIELDS['consumption'][0]
    readings = {value for field, value in document_rows if field == label}
    if len(readings) != 1:
        return []
    value = next(iter(readings))
    if not value.endswith(' kWh/100 km'):
        return []
    consumption = number(value.removesuffix(' kWh/100 km'), 1, 100)
    if consumption is None:
        return []
    annual_km = 15000
    energy = consumption * annual_km / 100
    energy_text = f'{energy:,.1f}'.replace(',', ' ').replace('.', ',')
    rows = [('Energia anual estimada', f'{energy_text} kWh')]
    tariff = number(os.getenv('CARBOT_ELECTRIC_TARIFF_EUR_KWH', ''), 0, 5)
    if tariff is None:
        rows.append(('Custo de carregamento', 'Por apurar · tarifa não configurada'))
    else:
        rows.extend([
            ('Tarifa configurada', f'{tariff:f}'.replace('.', ',') + ' €/kWh'),
            ('Custo anual estimado', money(energy * tariff)),
        ])
    return rows
