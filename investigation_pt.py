"""Public classified evidence, locally cross-checked. No external VIN lookup,
provider data export, AI-generated facts or persistent storage."""
import re
import unicodedata
from datetime import date
import listing_history as lh


def norm(value):
    return ' '.join(unicodedata.normalize('NFKD', str(value or '')).encode('ascii','ignore').decode().casefold().split())


COLORS = {'preto':'Preto','black':'Preto','branco':'Branco','white':'Branco','cinzento':'Cinzento','cinza':'Cinzento','grey':'Cinzento','gray':'Cinzento','prateado':'Prateado','silver':'Prateado','vermelho':'Vermelho','red':'Vermelho','azul':'Azul','blue':'Azul','verde':'Verde','green':'Verde','castanho':'Castanho','brown':'Castanho','bege':'Bege','beige':'Bege','amarelo':'Amarelo','yellow':'Amarelo','laranja':'Laranja','orange':'Laranja','roxo':'Roxo','purple':'Roxo','dourado':'Dourado','gold':'Dourado','rosa':'Rosa','pink':'Rosa'}
FUEL = {'gasolina':'Gasolina','petrol':'Gasolina','gasoline':'Gasolina','gasoleo':'Gasóleo','diesel':'Gasóleo','eletrico':'Elétrico','electric':'Elétrico','gpl':'GPL','lpg':'GPL'}
GEAR = {'manual':'Manual','automatica':'Automática','automatico':'Automática','automatic':'Automática','manual gearbox':'Manual','automatic gearbox':'Automática','cvt':'CVT','dct':'DCT'}
ORIGINS = {"nacional":"Nacional", "importado":"Importado", "importada":"Importado"}
COUNTRIES = {"portugal":"Portugal", "franca":"França", "alemanha":"Alemanha", "belgica":"Bélgica", "espanha":"Espanha", "paises baixos":"Países Baixos", "holanda":"Países Baixos", "italia":"Itália", "suica":"Suíça", "luxemburgo":"Luxemburgo", "reino unido":"Reino Unido"}
LABELS = {"origin":"Origem anunciada", "origin_country":"País de proveniência anunciado", 'make':'Marca','model':'Modelo','vehicle_type':'Tipo de veículo','version':'Versão','model_year':'Ano-modelo anunciado','abs':'ABS','power_cv':'Potência (cv)','battery_kwh':'Capacidade anunciada da bateria','color':'Cor','fuel':'Combustível','transmission':'Caixa','doors':'Portas','engine_size':'Cilindrada','power_kw':'Potência (kW)','co2':'CO₂','vin':'VIN'}
UNITS = {'battery_kwh':' kWh','power_cv':' cv','engine_size':' cm³','power_kw':' kW','co2':' g/km'}
# Exact field labels and bounded values; never take a colour from a photograph.
PATTERNS = {
 "origin":r"(?:origem(?: do ve[ií]culo)?)\s*[:=]\s*(nacional|importad[oa])\b",
 "origin_country":r"(?:pa[ií]s de proveni[eê]ncia|pa[ií]s de importa[cç][aã]o|importado de)\s*[:=]\s*(Portugal|França|Franca|Alemanha|Bélgica|Belgica|Espanha|Países Baixos|Holanda|Itália|Italia|Suíça|Suica|Luxemburgo|Reino Unido)\b",
 'make':r'^\s*marca\s*[:=]\s*([\w .-]{2,45})[ \t]*$',
 'model':r'^\s*modelo\s*[:=]\s*([\w .-]{1,55})[ \t]*$',
 'version':r'^\s*vers[aã]o\s*[:=]\s*([\w .-]{1,55})[ \t]*$',
 'model_year':r'^\s*(?:ano[- ]modelo|model year)\s*[:=]\s*([0-9]{4})[ \t]*$',
 'abs':r'^\s*ABS\s*[:=]\s*(sim|n[aã]o|opcional|de s[eé]rie)[ \t]*$',
 'vehicle_type':r'^\s*(?:tipo de ve[ií]culo|categoria)\s*[:=]\s*(motociclo|moto|autom[oó]vel)[ \t]*$',
 'color':r'(?:cor(?: exterior)?|cor da carroçaria)\s*[:=]\s*([A-Za-zÀ-ÿ]+)',
 'fuel':r'combust[ií]vel\s*[:=]\s*([A-Za-zÀ-ÿ]+)',
 'transmission':r'(?:caixa(?: de velocidades)?|transmiss[aã]o)\s*[:=]\s*([A-Za-zÀ-ÿ]+)',
 'doors':r'(?:n[úu]mero de portas|portas)\s*[:=]\s*([2-6])(?!\d)',
 'engine_size':r'cilindrada\s*[:=]\s*(\d{2,5})\s*(?:cm[³3]|cc)(?!\w)',
 'battery_kwh':r'^\s*(?:bateria|capacidade da bateria)\s*[:=]\s*(\d{1,3})\s*kWh[ \t]*$',
 'power_cv':r'pot[eê]ncia\s*[:=]\s*(\d{1,3})\s*cv\b',
 'power_kw':r'pot[eê]ncia\s*[:=]\s*(\d{1,3})\s*kW\b',
 'co2':r'(?:emiss[õo]es(?: de)?\s*)?CO[₂2]\s*[:=]\s*(\d{1,3})\s*g\s*/\s*km\b',
 'vin':r'(?:VIN|n[úu]mero de chassis)\s*[:=]\s*([A-HJ-NPR-Z0-9]{17})(?![A-Z0-9])',
}


def canonical(key,v):
    if key=="origin": return ORIGINS.get(norm(v))
    if key=="origin_country": return COUNTRIES.get(norm(v))
    if key in ('make', 'model', 'version'):
        value = ' '.join(str(v).split())
        return value if re.fullmatch(r'[\w .-]{1,55}', value) and re.search(r'[A-Za-z]', value) else None
    if key == 'model_year':
        return int(v) if re.fullmatch(r'[0-9]{4}', str(v)) and 1886 <= int(v) <= 2100 else None
    if key == 'abs':
        return {'sim':'Sim','nao':'Não','opcional':'Opcional','de serie':'De série'}.get(norm(v))
    if key == 'vehicle_type':
        return {'moto':'Motociclo','motociclo':'Motociclo','automovel':'Automóvel'}.get(norm(v))
    if key=='vin':
        v=str(v).upper(); return v if re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}',v,re.ASCII) else None
    if key in ('color','fuel','transmission'):
        return {'color':COLORS,'fuel':FUEL,'transmission':GEAR}[key].get(norm(v))
    if key in ('doors','engine_size','power_kw','power_cv','co2','battery_kwh'):
        if isinstance(v,bool) or not re.fullmatch(r'\d{1,5}(?:\.0)?',str(v)): return None
        n=int(float(v)); lo,hi={'doors':(2,6),'engine_size':(49,10000),'power_kw':(1,1500),'power_cv':(1,2000),'battery_kwh':(1,300),'co2':(0,1000)}[key]
        return n if lo<=n<=hi else None
    return None


def extract(payloads, plate):
    from vehicle_photos import plate_value, plate_match
    p=plate_value(plate)
    label=re.compile(r'\bmatr[ií]cula\s*[:=]?\s*'+r'[ \-–—]?'.join(p[i:i+2] for i in (0,2,4))+r'(?![A-Z0-9])',re.I)
    observations={}
    for payload in payloads:
        for result in payload.get('results',[])[:12]:
            if not isinstance(result,dict): continue
            src=lh.site(result.get('url'))
            if not src: continue
            raw=result.get('raw_content'); content=raw if isinstance(raw,str) and 0<len(raw)<=100000 else result.get('content')
            if not isinstance(content,str) or len(content)>100000: continue
            for block in re.split(r'\n\s*\n|\.{3}|…',content.replace('–','-').replace('—','-')):
                if len(block)>1200 or not label.search(block) or not plate_match(block,p): continue
                if lh.other_plates(block,p): continue
                # Reject prose about other vehicles, comparisons or ambiguous alternatives.
                if re.search(r'\b(?:outro veículo|outros veículos|comparação|exemplo|outra matrícula|não corresponde)\b',block,re.I): continue
                for key,pattern in PATTERNS.items():
                    matches=list(re.finditer(r'(?<!\w)'+pattern,block,re.I | re.M))
                    for m in matches:
                        tail=block[m.end():m.end()+20]
                        before=block[max(0,m.start()-18):m.start()]
                        if re.match(r'\s*(?:/|ou\b|e\b|h[ií]brid[oa]\b)',tail,re.I) or re.search(r'\b(?:não|sem|antig[ao])\s*$',before,re.I): continue
                        v=canonical(key,m.group(1))
                        if v is not None:
                            observations.setdefault(key,{}).setdefault(src[1],set()).add(v)
    # Keep distinct values, but do not turn disagreement into an asserted spec.
    return {key:sorted({v for values in sources.values() for v in values},key=str) for key,sources in observations.items()}


def compare(evidence, fields):
    """Return presentation-only rows. Never modify provider or history identity."""
    extra=[]; conflicts=[]
    for key,label in LABELS.items():
        values=evidence.get(key,[])
        if not isinstance(values,list): continue
        values=sorted({v for x in values if (v:=canonical(key,x)) is not None},key=str)
        if not values: continue
        baseline=canonical(key,fields.get(key))
        def fmt(v): return str(v)+UNITS.get(key,'')
        if len(values)>1:
            conflicts.append((label,'Anúncios divergentes: '+' / '.join(fmt(v) for v in values[:3])+(' / …' if len(values)>3 else '')))
        elif baseline is None and not fields.get(key):
            extra.append((label,fmt(values[0])))
        elif baseline is not None and baseline!=values[0]:
            conflicts.append((label,'Indicado: '+fmt(baseline)+' · Anunciado: '+fmt(values[0])))
    return extra,conflicts


def public_vin_sources(payloads, plate):
    """Extract independent public VIN candidates only from an explicit plate/VIN
    pair in one individual classified listing. Do not forward search queries,
    OCR guesses, provider fields, or raw content. Disagreement is retained."""
    from vehicle_photos import plate_value, plate_match
    p=plate_value(plate)
    label=re.compile(r'(?<!\w)matr[ií]cula\s*[:=]\s*'+r'[ \-]?'.join(p[i:i+2] for i in (0,2,4))+r'(?![A-Z0-9])',re.I)
    vin_label=re.compile(r'(?<!\w)(?:VIN|n[úu]mero de chassis)\s*[:=]\s*([A-HJ-NPR-Z0-9]{17})(?![A-Z0-9])',re.I)
    vin_token=re.compile(r'(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])',re.ASCII)
    excluded=re.compile(r'\b(?:não|nao|sem vin|outro veículo|outros veículos|comparação|exemplo|outra matrícula|sample|example|not|anterior|antig[ao])\b',re.I)
    found={}
    for payload in payloads:
        for item in payload.get('results',[])[:12]:
            source = lh.site(item.get('url')) if isinstance(item, dict) else None
            if not source:
                continue
            raw=item.get('raw_content'); content=raw if isinstance(raw,str) and 0<len(raw)<=100000 else item.get('content')
            if not isinstance(content,str) or len(content)>100000: continue
            for block in re.split(r'\n\s*\n|\.{3}|…',content.replace('–','-').replace('—','-')):
                if len(block)>1200 or not label.search(block) or not plate_match(block,p) or lh.other_plates(block,p) or excluded.search(block): continue
                matches={v.upper() for v in vin_label.findall(block)}
                tokens=set(vin_token.findall(block.upper()))
                if matches and tokens==matches:
                    for candidate in matches:
                        found.setdefault(candidate, []).append((source[1], lh.publication_signals(block, item), source[0]))
    return {
        vin: {min(group, key=lambda entry: entry[0])[2] for group in lh.publication_groups(entries)}
        for vin, entries in found.items()
    }


def public_vins(payloads, plate):
    return sorted(public_vin_sources(payloads, plate))


def resolve_public_vin(photos, provider, independent=None):
    """Accept a unique public candidate backed by two portals or a local match.
    Return the independent public value, never the provider value. No persistence."""
    if not isinstance(photos,dict) or photos.get('status') not in ('ok','partial'): return None,False
    candidates=photos.get('public_vins')
    if not isinstance(candidates,list): return None,False
    values={v for x in candidates if (v:=canonical('vin',x)) is not None}
    remote=canonical('vin',((provider or {}).get('fields') or {}).get('vin')) if (provider or {}).get('status')=='ok' else None
    expected=canonical('vin',independent)
    if len(values)>1 or any(v and values and v not in values for v in (remote,expected)): return None,True
    if len(values) == 1:
        candidate = next(iter(values))
        sources = (photos.get('public_vin_sources') or {}).get(candidate, ())
        if remote or len(set(sources)) >= 2:
            return candidate, False
    return None,False
