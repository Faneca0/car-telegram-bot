"""Local, evidence-only CarBot PNGs. No generative text or invented values."""
import io, re, hashlib, os, unicodedata
from datetime import date
from urllib.parse import quote, urlsplit, urlunsplit
from PIL import Image, ImageDraw, ImageOps
from visual_report import font, localized, market_values, section_map
import history_sources as hs
import investigation_pt
import purchase_intel
import evidence_report
import photo_history
import odometer_evidence
from portugal_costs import electric_scenario
from document_specs import FIELDS as DOCUMENT_FIELDS, BUDGET_FIELDS, ELECTRIC_FIELDS, IMPORT_FIELDS, REGISTRY_FIELDS

BG='#0A1423'; CARD='#142439'; LINE='#29415A'; INK='#F4F8FC'; MUTED='#AABCD0'; TEAL='#5EE8D2'; AMBER='#F5C778'; RED='#FFA0A1'
W=1080; M=48; MAX_H=7800

def value(x):
    if type(x) not in (str,int,float): return ''
    s=' '.join(str(x).split())
    if not s or s.casefold() in {'none','null','n/a','n/d','-','unknown','desconhecido','desconhecida','não apurado','não identificado','indeterminado','não encontrado','não encontrada','não disponível','não aplicável','not available','not specified','undefined','sem dados'}: return ''
    return re.sub(r'https?://\S+|www\.\S+','',s).strip()

def num(x): return f'{x:,}'.replace(',',' ') if type(x)==int else value(x)
def date_label(x):
    try: return date.fromisoformat(x).strftime('%d/%m/%Y')
    except (TypeError,ValueError): return value(x)
def join(*xs): return ' · '.join(value(x) for x in xs if value(x))
def row(label,x): return (label,value(x)) if value(x) else None

COLORS={'black':('Preto','#12151A'),'white':('Branco','#F5F5F5'),'red':('Vermelho','#D73D43'),'blue':('Azul','#347ACD'),'grey':('Cinzento','#8C969E'),'gray':('Cinzento','#8C969E'),'silver':('Prateado','#BAC4CB'),'green':('Verde','#40A56D'),'yellow':('Amarelo','#F4CF54'),'orange':('Laranja','#EE8B41'),'brown':('Castanho','#825439'),'beige':('Bege','#D6C09F'),'purple':('Roxo','#9257B5'),'gold':('Dourado','#C7A343'),'pink':('Rosa','#E797BD')}
COLOR_PT={pt.casefold():hexcode for pt,hexcode in COLORS.values()}
BODY={'hatchback':'Hatchback','sedan':'Berlina','saloon':'Berlina','station wagon':'Carrinha','estate':'Carrinha','wagon':'Carrinha','coupe':'Coupé','coupé':'Coupé','convertible':'Descapotável','cabriolet':'Descapotável','suv':'SUV','minivan':'Monovolume','mpv':'Monovolume','van':'Furgão','pickup':'Pick-up'}
def translated(k,v):
    if k=='color': return COLORS.get(v.casefold(),(v,None))[0]
    if k=='drive_type': return {'fwd':'Dianteira','front':'Dianteira','front wheel drive':'Dianteira','front-wheel drive':'Dianteira','front_wheel_drive':'Dianteira','rwd':'Traseira','rear':'Traseira','rear wheel drive':'Traseira','rear-wheel drive':'Traseira','rear_wheel_drive':'Traseira','awd':'Integral','4wd':'Integral','4x4':'Integral','all wheel drive':'Integral','all-wheel drive':'Integral','all_wheel_drive':'Integral'}.get(v.casefold(),v)
    if k=='body_class': return BODY.get(v.casefold(),v)
    if k=='fuel' and v.casefold()=='diesel': return 'Gasóleo'
    if k=='fuel' and v.casefold()=='lpg': return 'GPL'
    return localized(v)


def recall_summary(data):
    """Group model-level candidates into short Portuguese categories; never
    imply that a recall applies to this VIN or that all results were inspected."""
    groups={}
    rules=[('Distribuição / motor',r'courroie|chaine|arbre a cames|distribution|synchronisation'),
           ('Travagem',r'frein|pompe a vide|brak'),
           ('Airbags / retenção',r'airbag|coussin gonflable|ceinture de securite'),
           ('Rodas / pneus',r'pneu|roue|jante'),
           ('Combustível',r'carburant|gazole|essence|fuel'),
           ('Emissões / escape',r'azote|nox|adblue|ure[eé]|echappement|particules|emission'),
           ('Transmissão',r'transmission|embrayage|boite de vitesses'),
           ('Eletricidade / software',r'logiciel|electri|fusible|software'),
           ('Direção / suspensão',r'direction|suspension')]
    for e in data.get('records',[]):
        if not isinstance(e,dict): continue
        raw=unicodedata.normalize('NFKD',value(e.get('reason')).casefold()).encode('ascii','ignore').decode()
        if not raw: continue
        category=next((label for label,pattern in rules if re.search(pattern,raw)), 'Outras campanhas')
        groups[category]=groups.get(category,0)+1
    if not groups:
        excluded = data.get('excluded', 0)
        return ([('Âmbito documentado', f'{excluded} campanhas incompatíveis com os dados de fabrico.')] if excluded else []), ''
    total=data.get('total'); n=sum(groups.values())
    if type(total)!=int or total<n: total=n
    rows=[row('Por modelo',f'{total} campanhas possíveis')]
    # One line of counts per broad category, no verbatim foreign descriptions.
    ordered=sorted(groups.items(),key=lambda x:(-x[1],x[0]))
    for label,count in ordered[:5]: rows.append(row(label,f'{count} campanha'+('s' if count!=1 else '')))
    if len(ordered)>5: rows.append(row('Outras categorias',sum(v for _,v in ordered[5:])))
    note='Aplicação ao VIN não confirmada. Consulta o fabricante.'
    if data.get('excluded'):
        note+=f" {data['excluded']} campanhas excluídas pelo período documentado."
    if data.get('period_matches'):
        note+=f" {data['period_matches']} com período de fabrico compatível."
    if total>n: note+=f' Categorias resumem {n} de {total} registos.'
    for campaign in data.get('records', ()):
        period = campaign.get('production_period')
        if period and len(period) == 2 and len(rows) < 10:
            rows.append((f"Campanha {campaign['id']}", 'Fabrico · ' + ' a '.join(date_label(stamp) for stamp in period)))
    if data.get('stale'): note+=' Catálogo desatualizado.'
    return rows,note


def empty_message(provider):
    p=provider or {}; status=p.get('status')
    if status=='limit':
        why=p.get('limit_reason'); secs=p.get('retry_after')
        if why=='cooldown' and type(secs)==int and 0<secs<=120:
            return f'Intervalo entre consultas. Repete em {secs} s.'
        if why=='daily': return 'Limite diário de consultas atingido.'
        if why=='monthly': return 'Limite mensal de consultas atingido.'
        return 'Consultas temporariamente limitadas. Tenta mais tarde.'
    if status in ('unavailable','invalid_response'): return 'Consulta temporariamente indisponível. Tenta mais tarde.'
    if status=='not_found': return 'Matrícula sem correspondência nesta consulta.'
    return 'Consulta sem resultado'


def public_observations(photos, history):
    listings = (photos.get('listings') or ()) if photos.get('status') in ('ok', 'partial') else ()
    web = history.get('vin_web') or {}
    records = (web.get('records') or ()) if web.get('status') in ('ok', 'partial') else ()
    return sorted(listings, key=lambda entry: entry.get('date') or ''), [
        entry for entry in records if entry.get('category') in ('Anúncio', 'Leilão')
    ]


def public_links(photos, history):
    import listing_history
    import vin_international

    listings, records = public_observations(photos, history)
    links = []
    for index, listing in enumerate(listings, 1):
        for portal, url in listing.get('sources', ()):
            if listing_history.site(url):
                links.append((f'Anúncio PT {index} · {portal}', url))
    for index, entry in enumerate(records, 1):
        url = entry.get('url')
        if vin_international.category(url):
            parsed = urlsplit(url)
            links.append((f'Registo VIN {index} · {parsed.hostname}', url))
    return [(label, urlunsplit(('https', parsed.hostname, quote(parsed.path, safe='/%-._~'), '', '')))
            for label, url in links if (parsed := urlsplit(url)).hostname]


def _internal_displacement_warning(rows):
    import re
    data=[(str(r[0]).casefold(),str(r[1])) for r in rows if isinstance(r,(tuple,list)) and len(r)==2]
    cc=next((v for k,v in data if k=="cilindrada"),"")
    m=re.fullmatch(r"([0-9]{3,5})(?:cm[³3]|cc)?",cc.lower().replace(" ","").replace(".",""))
    if not m: return None
    actual=int(m.group(1))
    versions=[v for k,v in data if k=="versão possível"]
    matches=[re.search(r"(?<![0-9.,])([0-9][.,][0-9])[ ]*(?:TFSI|TSI|TDI|TDCI|CDTI|HDI|DCI|JTD|TCE|GDI|MPI|THP|PURETECH|BLUEHDI)(?![A-Z0-9])",v,re.I) for v in versions]
    if not matches or not all(matches): return None
    nominal=sorted({round(float(x.group(1).replace(",","."))*1000) for x in matches})
    if any(abs(actual-x)<=100 for x in nominal): return None
    return str(actual)+" cm³ incompatível com as motorizações possíveis ("+", ".join(str(x)+" cm³ nominais" for x in nominal)+"). Confirmar no DUA."


def blocks(fields, analysis, report, provider=None, history=None, photos=None, show_investigation=False):
    """Positive allowlists, not a blacklist of unavailable prose. Keep source metadata in collectors; render only useful values."""
    provider=provider or {}; history=history or {}; photos=photos or {}; fields=fields or {}; analysis=analysis or {}
    remote=provider.get('fields',{}) if provider.get('status')=='ok' else {}; mot=history.get('mot') or {}
    sections=section_map(report); out=[]
    def add(title, rows, note='', chart=None, images=None):
        rows=[x for x in rows if x and x[1]]
        if rows or images: out.append(dict(title=title,rows=rows,note=note,chart=chart,images=images or []))
    spec=dict(fields); spec.update(remote)
    if mot.get('status')=='ok' and mot.get('lookup_kind')=='registration':
        for k in ('fuel','engine_size','first_registration'): 
            if mot.get(k) is not None: spec[k]=mot[k]
    labels={'year':'Ano','version':'Versão','fuel':'Combustível','engine_size':'Cilindrada','power_hp':'Potência','power_kw':'Potência (kW)','engine_code':'Código do motor','first_registration':'Primeira matrícula','color':'Cor','transmission':'Caixa','drive_type':'Tração','doors':'Portas','body_class':'Carroçaria','weight':'Tara','emission_class':'Classe Euro','co2':'CO₂','vin':'VIN indicado'}
    units={'engine_size':' cm³','power_hp':' hp','power_kw':' kW','co2':' g/km','weight':' kg'}
    rows=[]
    for k,label in labels.items():
        v=value(spec.get(k))
        if v: rows.append(row(label,date_label(v) if k=='first_registration' else translated(k,v)+units.get(k,'')))
    options=spec.get('version_options')
    if isinstance(options,list) and not spec.get('version'):
        rows.extend(row('Versão possível',v) for v in options if value(v))
    if not remote and not spec.get('fuel') and fields.get('engine'): rows.append(row('Motor',localized(fields['engine'])))
    if str(fields.get('specs_source','')).startswith('NHTSA vPIC') and not remote:
        # Direct VIN route: display model-year as indicative instead of registration year.
        rows=[(l if l!='Ano' else 'Ano-modelo',v) for l,v in rows]
        for k,label in purchase_intel.LABELS.items():
            if k not in labels and k not in ('make','model','electrification','battery_type','battery_kwh','charger_kw') and value(spec.get(k)):
                rows.append(row(label,spec[k]))
        add('Ficha técnica',rows,'Descodificação indicativa do VIN.')
    else: add('Ficha técnica',rows)
    if not history.get('identity_conflict'):
        decoded, differences=purchase_intel.technical_rows(history.get('vpic'),spec)
        # Translate enumerated values using existing display helpers, preserve raw meaningful values.
        add('Características pelo VIN',[entry for entry in decoded if entry[0] not in {purchase_intel.LABELS[k] for k in ('electrification','battery_type','battery_kwh','charger_kw')}],'Descodificação indicativa; ano-modelo e país de fabrico não equivalem à matrícula ou origem de importação.')
        add('Divergências de identificação',differences,'Incompatibilidades a confirmar no DUA; não comprovam clonagem.')
    if photos.get('status') in ('ok','partial'):
        declared, contradictions = investigation_pt.compare(photos.get('technical_evidence') or {},spec)
        add('Características anunciadas',declared,'Informação declarada em anúncios; não confirmada.')
        add('Divergências nos dados',contradictions,'Indícios documentais; não são prova de erro ou fraude.')
    if show_investigation and not history.get("identity_conflict"):
        warning=_internal_displacement_warning(rows)
        if warning: add("Validação técnica",[row("Cilindrada",warning)],"Rever a avaliação comercial se depender da motorização.")

    if show_investigation:
        def _status_painel(d):
            if not isinstance(d,dict) or not d.get("status"): return "Sem estado registado"
            return {"ok":"Resposta recebida","partial":"Resultado parcial","disabled":"Desativado","unavailable":"Indisponível","error":"Erro na consulta","restricted":"Consulta restrita","not_found":"Sem resultados encontrados"}.get(d.get("status"),"Estado não confirmado")
        if history.get("identity_conflict"):
            add("Estado da investigação",[row("Identidade","Conflito por esclarecer")])
        else:
            ps=_status_painel(photos)
            if photos.get("status") in ("ok","partial") and not photos.get("photos"): ps += " · sem fotografias validadas"
            add("Estado da investigação",[row("Descodificação VIN",_status_painel(history.get("vpic"))),row("Pesquisa internacional",_status_painel(history.get("vin_web"))),row("Fotografias reais",ps),row("Leilões",_status_painel(history.get("auction"))),row("Inspeções",_status_painel(history.get("mot"))),row("Análise visual IA",_status_painel(history.get("visual")))],"A ausência de resultados não comprova a ausência de histórico.")

    inspection=[]
    if remote.get('mot_status') in ('Valid','NotValid'):
        inspection.append(row('Estado indicado','Válida' if remote['mot_status']=='Valid' else 'Não válida'))
    if remote.get('mot_expiry'): inspection.append(row('Validade indicada',date_label(remote['mot_expiry'])))
    add('Inspeção periódica',inspection)
    m=market_values(report)
    if m and int(m.group(3))>0:
        low,high=[int(x.replace(' ','').replace('€','')) for x in m.group(1).split(' – ')]; med=int(m.group(2).replace(' ','').replace('€',''))
        src='MyCarPlate' if 'MyCarPlate — estimativa' in report else 'TransparentCars'
        stamp=(provider.get('market') or {}).get('as_of') if src=='MyCarPlate' else None
        mr=[row('Comparáveis',m.group(3)),row('Data da estimativa',date_label(stamp))]
        for line in sections.get('3','').splitlines():
            if re.match(r'^Preço pedido(?: declarado)?:',line): mr.append(row('Preço pedido',line.split(':',1)[1].strip()))
        # Compare only a recent, unambiguous advertised price with a dated,
        # sufficiently sampled market reference. Not an appraisal of condition.
        if photos.get('status') in ('ok','partial') and not history.get('identity_conflict') and int(m.group(3))>=5 and med>0:
            try: recent_market=0<=(date.today()-date.fromisoformat(stamp)).days<=30
            except (ValueError,TypeError): recent_market=False
            candidates=[]
            for listing in photos.get('listings',[]) or []:
                try:
                    d=date.fromisoformat(listing.get('date')); p=listing.get('price')
                    if 0<=(date.today()-d).days<=30 and type(p)==int and p>0: candidates.append((d,p))
                except (ValueError,TypeError,AttributeError): pass
            if candidates and recent_market:
                latest=max(d for d,_ in candidates); prices={p for d,p in candidates if d==latest}
                if len(prices)==1:
                    price=next(iter(prices)); diff=price-med
                    mr.extend([row('Preço anunciado',join(num(price)+' €',date_label(latest.isoformat()))),row('Face à mediana',('+' if diff>0 else '−' if diff<0 else '')+num(abs(diff))+' € ('+f'{diff/med:+.1%}'.replace('.',',')+')')])
        add('Mercado',mr,'Estimativa a partir de preços de anúncio, não de venda.',('range',low,med,high))
    timeline=[]
    for e in analysis.get('timeline',[]) or []:
        try:
            d=date.fromisoformat(e['date']); km=e['mileage']
            if type(km)==int and km>=0 and d<=date.today(): timeline.append((d,km,e))
        except (TypeError,KeyError,ValueError): pass
    timeline.sort(key=lambda x:x[:2]); kmrows=[row(d.strftime('%d/%m/%Y'),join(num(km)+' km','verificada' if e.get('verified') else 'não verificada')) for d,km,e in timeline]
    if type(remote.get('reported_km'))==int: kmrows.append(row('Leitura indicada',num(remote['reported_km'])+' km · sem data'))
    for line in sections.get('2','').splitlines():
        if line.startswith('Km declarados:'): kmrows.append(row('Declarados',line.split(':',1)[1].strip()))
    add('Quilometragem',kmrows,'',('km',[(d,k) for d,k,_ in timeline]) if len({d for d,_,_ in timeline})>=2 else None)
    alerts=[]
    if history.get('identity_conflict'):
        alerts.append(row('VIN','Identificadores incompatíveis; pesquisa internacional suspensa.'))
    for a in analysis.get('alerts',[]):
        if a.get('code') in {'MILEAGE_ROLLBACK','SAME_DAY_CONFLICT','IDENTITY_CONFLICT','FAST_INCREASE','UNCONFIRMED_IDENTITY','INVALID_RECORDS','EXCLUDED_RECORDS','LOW_USAGE'}:
            alerts.append(row('Atenção',a.get('message')))
    for line in report.splitlines():
        if line.startswith('Divergência entre dados declarados e anteriores:'): alerts.append(row('Identificação',line))
        if line.startswith('A quilometragem declarada é inferior'): alerts.append(row('Quilometragem',line))
    add('Inconsistências',alerts,'Indícios documentais; não são prova de fraude.')
    r=history.get('recalls') or {}
    if r.get('status')=='ok' and r.get('records'):
        rr,note=recall_summary(r)
        add('Campanhas possíveis',rr,note)
    for l in sections.get('4','').splitlines():
        if re.search(r'mercado EUA\): [1-9]\d* campanhas identificadas',l): add('Campanhas EUA', [row('Campanhas',re.search(r'[1-9]\d* campanhas identificadas',l).group(0))], 'Possíveis por modelo; aplicação ao VIN não confirmada.')
    a=history.get('auction') or {}; ar=[]
    if a.get('status')=='ok':
        for e in a.get('lots',[]):
            ar.append(row(join(date_label(e.get('date')),e.get('platform')),join('Lote '+value(e.get('lot')) if value(e.get('lot')) else '',e.get('location'),e.get('outcome')) or 'Registo de leilão'))
            for k,label in [('damage','Dano principal'),('secondary','Dano secundário'),('loss','Tipo de perda declarado'),('title','Documento')]: ar.append(row(label,e.get(k)))
            if type(e.get('km'))==int: ar.append(row('Odómetro do lote',num(e['km'])+' km · não verificado'))
            if type(e.get('price_usd'))==int: ar.append(row('Venda indicada',num(e['price_usd'])+' USD'))
            if e.get('photos'): ar.append(row('Fotos indicadas',e['photos']))
        for e in a.get('sales',[]): ar.append(row(join(date_label(e.get('date')),e.get('platform')),join(e.get('status'),str(e['price'])+' (moeda não confirmada)' if e.get('price') is not None else '')))
        add('Leilões e danos declarados',ar,'Danos declarados em leilão; não equivalem a sinistro confirmado.')
    public_listings, public_records = public_observations(photos, history)
    web=history.get('vin_web') or {}; wr=[]; web_prices=set()
    if web.get('status') in ('ok', 'partial'):
        for index, e in enumerate(public_records, 1):
            details=join('Lote '+value(e.get('lot')) if value(e.get('lot')) else '',num(e['km'])+' km · declarados' if type(e.get('km'))==int else '', num(e['price_eur'])+' € · anunciados' if type(e.get('price_eur'))==int else '', 'Dano declarado: '+value(e['damage']) if value(e.get('damage')) else '')
            if details: wr.append(row(join(f'Registo VIN {index}', e['category'], date_label(e.get('date')) or 'Data por apurar'),details))
            stamp = hs.day(e.get('date'))
            if e['category'] == 'Anúncio' and stamp and type(e.get('price_eur')) is int and e['price_eur'] > 0:
                web_prices.add((date.fromisoformat(stamp), e['price_eur']))
        add('Registos públicos por VIN',wr,'Correspondências textuais; não certificam venda, sinistro ou quilometragem.')
        if wr and len(web_prices) >= 2 and len(web_prices) == len({stamp for stamp, _ in web_prices}):
            out[-1]['price_chart'] = ('price', sorted(web_prices))
    stats=hs.mot_summary(mot)
    if stats and stats['tests']:
        mr=[row('Inspeções',stats['tests']),row('Aprovações',stats['passed']),row('Reprovações',stats['failed'])]
        if stats['defects']: mr.extend([row('Defeitos / observações',stats['defects']),row('Graves / perigosos',f"{stats['major']} / {stats['dangerous']}")])
        for t in mot.get('tests',[]):
            mr.append(row(date_label(t.get('date')),join('Aprovado' if t.get('result')=='PASSED' else 'Reprovado',num(t['km'])+' km' if type(t.get('km'))==int else '')))
            for d in t.get('defects',[]): mr.append(row(hs.defect_category(d),d.get('text')))
        add('Inspeções britânicas',mr,join('Ocorrências históricas, não diagnóstico atual','Registos parciais' if stats['partial'] else ''))
    docs=[]
    for l in history.get('documents',[]):
        if l.startswith('• '):
            parts=l[2:].split(' · ',2)
            docs.append(row('Menção',join(parts[0],date_label(parts[1]) if len(parts)>1 and re.fullmatch(r'\d{4}-\d{2}-\d{2}',parts[1]) else '')))
    add('Documentos associados',docs,'Menções não verificadas; podem incluir negações e não comprovam ocorrências.')
    cr=[]; cost=sections.get('5','')
    if cost.startswith('5. Custos de utilização em Portugal — estimativas'):
        for l in cost.splitlines():
            if 'média diária DGEG' in l: cr.append(row('Combustível',l.split(' (hora')[0].replace('média diária DGEG, Portugal Continental','média diária · Portugal Continental')))
            elif re.match(r'^• [568] L/100 km:',l): cr.append(row(l.split(':',1)[0][2:],l.split(':',1)[1].strip()))
            elif l.startswith('NEDC:'): cr.append(row('IUC 2026 · cenário B',l))
        add('Custos estimados',cr,join('15 000 km/ano; consumo hipotético' if any(x and x[0]=='Combustível' for x in cr) else '', 'IUC sujeito a categoria, ciclo e elegibilidade; não é liquidação oficial' if any(x and x[0].startswith('IUC') for x in cr) else ''))
    mech=[]; pending=False
    for l in sections.get('7','').splitlines():
        if l.startswith('Verificações preventivas'): break
        if l.startswith(('• Família PureTech','• Possível família PureTech','• Família 1.5 BlueHDi','• Possível 1.5 BlueHDi','• Depósito de ureia/AdBlue')):
            mech.append(row('Família / sistema',l[2:])); pending=True
        elif pending and l.startswith('  ') and not l.strip().startswith('Fonte:'): mech.append(row('Verificação',l.strip()))
        else: pending=False
    add('Mecânica · problemas documentados',mech,'Correspondência possível de família; não são avarias detetadas neste veículo.')
    listings = public_listings
    lr=[]; points=[]; prices=[]
    for index, l in enumerate(listings, 1):
        k,p=l.get('km'),l.get('price'); v=join(num(p)+' €' if type(p)==int else '',num(k)+' km' if type(k)==int else '')
        if v:
            lr.append(row(join(f'Anúncio PT {index}', date_label(l.get('date')) or 'Data por apurar',
                               l.get('source')), v))
        if l.get('date'):
            try:
                stamp=date.fromisoformat(l['date'])
                if stamp<=date.today():
                    if type(k)==int and k>=0: points.append((stamp,k))
                    if type(p)==int and p>0: prices.append((stamp,p))
            except (ValueError,TypeError): pass
    add('Danos declarados em anúncios', [
        (join(f'Anúncio PT {index}', l.get('source')),
         join(date_label(l.get('date')) or 'Data por apurar', l['damage']))
        for index, l in enumerate(listings, 1) if l.get('damage')
    ], 'Declaração pública associada por matrícula. A ocorrência e a causa ficam por confirmar.')
    if any(a[0]<b[0] and a[1]>b[1] for a in points for b in points): lr.append(row('Atenção','Descida entre quilometragens anunciadas; não prova adulteração.'))
    add('Anúncios e preços',lr,'Valores anunciados; não confirmam venda ou quilometragem real.',('km',sorted(set(points))) if len({d for d,k in points})>=2 and len(set(points))==len({d for d,k in points}) else None)
    if lr and len({d for d,p in prices})>=2 and len(set(prices))==len({d for d,p in prices}):
        out[-1]['price_chart']=('price',sorted(set(prices)))
    add('Carregamento elétrico · 20% a 80%', history.get('charging_profile', ()),
        'Cenário com capacidade utilizável e potência máxima declaradas. Os tempos e o custo excluem perdas, variação da potência e taxas fixas.')
    add('Carregamento · referência do fabricante', history.get('charging_reference', ()),
        'Tempo publicado para a versão indicada, sujeito às condições de carregamento.')
    add('Fontes de carregamento', history.get('charging_links', ()))
    add('Desde a última consulta', history.get('query_changes', ()),
        'Alterações observadas em fontes públicas, com a cobertura disponível em cada consulta.')
    add('Ligações dos registos públicos', public_links(photos, history))
    personal=[]; pkm=[]; pprice=[]
    for e in history.get('personal_observations',[]):
        try:
            stamp=date.fromisoformat(e['date']); km=e.get('km'); price=e.get('price')
            if stamp>date.today(): continue
        except (ValueError,TypeError,KeyError): continue
        detail=join(num(km)+' km' if type(km)==int else '',num(price)+' €' if type(price)==int else '')
        if detail: personal.append(row(date_label(e['date']),detail))
        if type(km)==int: pkm.append((stamp,km))
        if type(price)==int: pprice.append((stamp,price))
    if any(a[0]<b[0] and a[1]>b[1] for a in pkm for b in pkm): personal.append(row('Atenção','Descida entre leituras pessoais; confirmar odómetro.'))
    pk=sorted(set(pkm)); pp=sorted(set(pprice))
    add('Registos pessoais',personal,'Valores declarados pelo utilizador.',('km',pk) if len({d for d,k in pk})>=2 and len({d for d,k in pk})==len(pk) else None)
    if personal and len({d for d,k in pp})>=2 and len({d for d,k in pp})==len(pp): out[-1]['price_chart']=('price',pp)
    archived=[]
    for e in history.get('archived_facts',[]):
        if not isinstance(e,dict): continue
        stamp=date_label(e.get('date')); detail=join(num(e['km'])+' km' if type(e.get('km'))==int else '',num(e['price'])+' €' if type(e.get('price'))==int else '')
        if stamp and detail: archived.append(row(stamp,join(e.get('source') if e.get('source')!='Inspeção DVSA' else 'Inspeção',detail)))
    if not history.get('identity_conflict'):
        add('Registos recuperados do arquivo',archived,'Valores históricos, não necessariamente atuais.'+(' Dados de inspeção: DVSA · Open Government Licence v3.0.' if any(e.get('source')=='Inspeção DVSA' for e in history.get('archived_facts',[]) if isinstance(e,dict)) else ''))
    visual=history.get('visual') or {}
    if visual.get('status')=='ok' and not history.get('identity_conflict'):
        vr=[row(zone,typ) for zone,typ in visual.get('rows',[]) if zone in purchase_intel.ZONES.values() and typ in purchase_intel.TYPES.values()]
        add('Observações visuais · IA',vr,join(visual.get('association'),'Suspeitas visuais; não são diagnóstico nem prova de sinistro.'))
        if vr: out[-1]['zone_map']=[z for z,_ in vr if z!='Zona não localizada']
    pictures=[]
    dated_pictures = []
    for item in photos.get('photos',[]) if photos.get('status') in ('ok','partial') else []:
        try:
            with Image.open(io.BytesIO(item['data'])) as im:
                if im.width*im.height>12_000_000: continue
                caption = 'Matrícula coincidente por OCR'
                if item.get('published_on'):
                    caption = join(caption, 'Anúncio de ' + date_label(item['published_on']), item.get('source'))
                picture = im.convert('RGB')
                pictures.append((picture, caption))
                if item.get('published_on'):
                    dated_pictures.append((picture, item['published_on']))
        except (KeyError,ValueError,OSError,TypeError): pass
    add('Fotografias públicas',[],'Correspondência OCR indicativa; identidade, data e danos não certificados.',images=pictures)
    if not history.get('identity_conflict') and not any(
            alert.get('code') == 'IDENTITY_CONFLICT' for alert in analysis.get('alerts', ())):
        comparison = photo_history.side_by_side(dated_pictures)
        if comparison:
            add('Fotografias de épocas diferentes', [],
                'As datas correspondem às publicações. Confirma a identidade e o estado nas fontes.', images=[comparison])
    decoded_specs = (history.get('vpic') or {}).get('specs', {})
    if str(fields.get('specs_source', '')).startswith('NHTSA vPIC'):
        decoded_specs = {**fields, **decoded_specs}
    electric_keys = ('electrification', 'battery_type', 'battery_kwh', 'charger_kw')
    if not history.get('identity_conflict') and any(decoded_specs.get(k) for k in electric_keys):
        add('Elétrico ou híbrido · dados indicativos', [
            row(purchase_intel.LABELS[k], value(decoded_specs[k]) + purchase_intel.UNITS.get(k, ''))
            for k in electric_keys if value(decoded_specs.get(k))
        ], 'Fonte NHTSA vPIC. Confirma a versão, a capacidade utilizável e o carregamento com o fabricante.')
    document_rows = history.get('document_specs', [])
    import_labels = {DOCUMENT_FIELDS[key][0] for key in IMPORT_FIELDS}
    registration = [row for row in document_rows if row[0] in import_labels]
    budget_labels = {DOCUMENT_FIELDS[key][0] for key in BUDGET_FIELDS}
    electric_labels = {DOCUMENT_FIELDS[key][0] for key in ELECTRIC_FIELDS}
    electric_document_rows = [row for row in document_rows if row[0] in electric_labels]
    registry_labels = {label for label, _ in REGISTRY_FIELDS.values()}
    other_document_rows = [row for row in document_rows
                           if row[0] not in import_labels | budget_labels | electric_labels | registry_labels]
    if not history.get('identity_conflict') and not any(
            alert.get('code') == 'IDENTITY_CONFLICT' for alert in analysis.get('alerts', ())):
        add('Situação jurídica · certidão associada',
            [row for row in document_rows if row[0] in registry_labels],
            'Indicações do documento associado. Confirma a situação em vigor no IRN. A cobertura limita-se aos campos apresentados.')
    add('Ficha técnica documental', other_document_rows, 'Campos associados pelo utilizador. Confirma no original.')
    add('Proveniência e matrícula', registration,
        'Dados de documentos associados. País de proveniência refere-se à origem declarada, não ao fabrico.')
    add('Bateria e carregamento · dados documentais', electric_document_rows,
        'Especificações dos documentos associados. O SoH exige uma medição própria.')
    finance = history.get('finance')
    if finance:
        import_rows = (finance.get('importacao') or ('', [], ''))[1]
        import_relevant = any(label != 'Orçamento por apurar' for label, _ in import_rows)
        missing_finance = []
        for key, (title, rows, note) in finance.items():
            if key in ('isv', 'importacao') and not import_relevant:
                continue
            usable = [(label, detail) for label, detail in rows
                      if detail != 'Por apurar' and 'por apurar' not in label.casefold()]
            missing_finance.extend((label, detail) for label, detail in rows
                                   if 'por apurar' in label.casefold())
            if usable:
                add(title, usable, note)
        add('Dados em falta · custos e impostos', list(dict.fromkeys(missing_finance)),
            'Os subtotais apresentados incluem apenas componentes disponíveis.')
    else:
        add('Carregamento · estimativa anual', electric_scenario(electric_document_rows),
            'Cenário de 15 000 km elétricos/ano, com consumo homologado. Perdas de carregamento e taxas fixas excluídas.')
        add('Orçamento de importação', history.get('import_budget', []),
            'Estimativa a partir do preço pedido e dos montantes dos documentos associados. Confirma o ISV e o IVA aplicáveis com a AT.')
    add('Sinistros · documentos associados', [(stamp, 'Data indicada no comprovativo de seguro ou peritagem.')
                                              for stamp in history.get('pt_claims', ())],
        'Confirma o original e os períodos cobertos pela seguradora.')
    if not history.get('identity_conflict'):
        add('Consultas oficiais assistidas',
            [(detail, f'{label} · {url}') for label, url, detail in history.get('assisted_checks', ())],
            'A consulta é efetuada no portal. As ligações não enviam a matrícula ou VIN.')
    add('Inspeções documentais', history.get('document_inspections', []),
        'Resultados declarados nos relatórios associados. Confirma a validade no original.')
    if history.get('battery_rows'):
        add('Bateria · SoH documental', history['battery_rows'], 'Confirma o relatório e o método de medição.')
    public_search_partial = any(source.get('status') == 'partial' for source in (photos, web))
    add('Cruzamento da quilometragem', odometer_evidence.reconcile(analysis, history, photos, include_latest=True),
        join('Valores mais recentes entre os registos encontrados. Confirma os documentos no original.',
             'Os valores anunciados são declarações públicas.',
             'Pesquisa pública parcial.' if public_search_partial else ''))
    add('Utilização observada · odómetro', odometer_evidence.usage(analysis, history),
        'A média anualizada descreve apenas o intervalo indicado. A maior leitura histórica não estima a quilometragem atual.')
    european_market = history.get('european_market') or {}
    add('Comparáveis europeus · anúncios', european_market.get('rows', []), european_market.get('note', ''))
    for title, rows, note in (history.get('mechanical') or {}).get('sections', ()):
        add(title, rows, note)
    if history.get('purchase_review'):
        for title, rows, note in evidence_report.sections(history['purchase_review']):
            add(title, rows, note)
    return out

# Independent curated public model catalogue; no plate/VIN or provider payload sent.
# Fixed file titles, generation windows (boundary years intentionally avoided if ambiguous).
CATALOGUE={
 ('audi','a1'):[(2011,2017,'Audi A1 1.4 T Front.JPG','Thomas doerfer','CC BY 3.0')],
 ('renault','clio'):[(2013,2018,'Renault CLIO IV.JPG','Geonidiusz','CC BY-SA 3.0')],
 ('opel','corsa'):[(2007,2013,'Opel Corsa D front.jpg','M 93','CC BY-SA 3.0')],
}
def norm(s): return re.sub(r'[^a-z0-9]','',unicodedata.normalize('NFKD',value(s)).encode('ascii','ignore').decode().lower())
def model_photo(fields, provider=None):
    if os.getenv('CONNECTORS_ALLOW_EXTERNAL','1')!='1': return None
    try: year=int(fields.get('year'))
    except (ValueError,TypeError): year=0
    for lo,hi,title,author,license in CATALOGUE.get((norm(fields.get('make')),norm(fields.get('model'))),[]):
        if not lo<=year<=hi: continue
        name=title.replace(' ','_'); digest=hashlib.md5(name.encode()).hexdigest(); url='https://upload.wikimedia.org/wikipedia/commons/'+digest[0]+'/'+digest[:2]+'/'+quote(name)
        try:
            from vehicle_photos import download_image
            data=download_image(url)
            with Image.open(io.BytesIO(data)) as im:
                if im.width*im.height>12_000_000: return None
                pic=ImageOps.exif_transpose(im).convert('RGB'); pic.thumbnail((850,600))
            return pic, 'Foto ilustrativa do modelo · não é este veículo', f'{author} / Wikimedia Commons · {license} · {title} (redimensionada) · creativecommons.org/licenses/{"by-sa" if "BY-SA" in license else "by"}/3.0/'
        except Exception: break
    from model_catalogue import lookup
    return lookup(fields)


def render(identifier, fields, analysis, report, provider=None, history=None, photos=None, model=None, show_investigation=False):
    """PNG pages; only split if the Telegram photo dimension limit requires it."""
    items=blocks(fields,analysis,report,provider,history,photos,show_investigation=show_investigation); pages=[]; im=None; d=None; y=0; current=''; credits=[]
    name=join(fields.get('make'),fields.get('model')).replace(' · ',' ') or 'Consulta automóvel'
    def text(x,y,s,size=32,color=INK,bold=False): d.text((x,y),str(s),font=font(size,bold),fill=color)
    def wrap(s,width,size,bold=False):
        f=font(size,bold); out=[]; cur=''
        for word in str(s).split():
            while d.textlength(word,font=f)>width:
                cut=1
                while cut<len(word) and d.textlength(word[:cut+1],font=f)<=width: cut+=1
                if cur: out.append(cur); cur=''
                out.append(word[:cut]); word=word[cut:]
            test=join_words(cur,word)
            if cur and d.textlength(test,font=f)>width: out.append(cur); cur=word
            else: cur=test
        if cur: out.append(cur)
        return out
    def join_words(a,b): return (a+' '+b).strip()
    def lines(x,y,s,width,size=30,color=INK,bold=False):
        for line in wrap(s,width,size,bold): text(x,y,line,size,color,bold); y+=size+10
        return y
    def panel(x,y,x2,y2): d.rounded_rectangle((x,y,x2,y2),radius=24,fill=CARD,outline=LINE,width=2)
    def finish():
        nonlocal y
        if credits:
            d.line((M,y,W-M,y),fill=LINE,width=1); y+=12
            for credit in credits: y=lines(M,y,credit,W-2*M,17,MUTED)+4
            credits.clear()
        y+=25
        b=io.BytesIO(); im.crop((0,0,W,y)).save(b,'PNG',optimize=True); pages.append(b.getvalue())
    def new(first=False):
        nonlocal im,d,y
        im=Image.new('RGB',(W,MAX_H),BG); d=ImageDraw.Draw(im); y=40
        text(M,y,'CARBOT  /  DOSSIÊ AUTOMÓVEL',27,TEAL,True); y+=52
        platew=min(W-2*M,int(d.textlength(identifier,font=font(48,True)))+100)
        d.rounded_rectangle((M,y,M+platew,y+74),radius=13,fill='#F2F6FC'); d.rounded_rectangle((M,y,M+48,y+74),radius=10,fill='#2253A3'); text(M+65,y+7,identifier,48,BG,True); y+=93
        y=lines(M,y,name,W-2*M,46,INK,True)+20
        if first and model:
            pic,lab,credit=model; pic=pic.copy(); pic.thumbnail((int(W*0.28),200)); im.paste(pic,((W-pic.width)//2,y)); y+=pic.height+10
            y=lines(M,y,lab,W-2*M,23,MUTED)+16
            if credit: credits.append(credit)
    def ensure(h):
        if y+h+350>MAX_H:
            finish(); new()
            if current: heading(current+' · continuação')
    def heading(s):
        nonlocal y
        ensure(180); d.rounded_rectangle((M,y+5,M+12,y+40),radius=5,fill=TEAL); y=lines(M+30,y,s,W-2*M-30,35,INK,True)+15
    def item(label,val):
        nonlocal y
        l=wrap(label,280,26,True); v=wrap(val,610,30)
        for offset in range(0,max(len(l),len(v)),100):
            ll=l[offset:offset+100]; vv=v[offset:offset+100]; h=max(len(ll)*36,len(vv)*40)+34; ensure(h); panel(M,y,W-M,y+h)
            for j,line in enumerate(ll): text(M+24,y+15+j*36,line,26,MUTED,True)
            for j,line in enumerate(vv): text(M+334,y+14+j*40,line,30)
            if label=='Cor' and val.casefold() in COLOR_PT:
                d.ellipse((W-M-62,y+16,W-M-26,y+52),fill=COLOR_PT[val.casefold()],outline=MUTED,width=2)
            y+=h+8
    def chart(c):
        nonlocal y
        ensure(310); panel(M,y,W-M,y+286); left=160; right=920
        if c[0]=='range':
            _,lo,med,hi=c; x=left+(right-left)*(med-lo)/max(1,hi-lo); x=(left+right)/2 if hi==lo else x
            text(M+30,y+24,'Faixa de mercado',28,MUTED,True); d.line((left,y+135,right,y+135),fill=TEAL,width=6)
            for pos in (left,x,right): d.ellipse((pos-8,y+127,pos+8,y+143),fill=TEAL)
            for pos,label,price in [(left,'Inferior',lo),(right,'Superior',hi)]:
                d.text((pos,y+165),label,font=font(24),fill=MUTED,anchor='mt'); d.text((pos,y+202),num(price)+' €',font=font(30,True),fill=INK,anchor='mt')
            d.text((max(190,min(890,x)),y+82),'Mediana · '+num(med)+' €',font=font(30,True),fill=TEAL,anchor='mt')
        else:
            pts=c[1]; lo=min(k for _,k in pts); hi=max(k for _,k in pts); start=min(a for a,_ in pts); end=max(a for a,_ in pts); span=max(1,(end-start).days)
            text(M+30,y+20,'Evolução · preços anunciados (€)' if c[0]=='price' else 'Evolução · km',26,MUTED,True)
            for yy,v in [(y+70,hi),(y+210,lo)]: d.line((200,yy,970,yy),fill=LINE,width=2); text(M+20,yy-10,num(v),22,MUTED)
            coords=[(200+(a-start).days/span*770,y+210-(k-lo)/max(1,hi-lo)*140) for a,k in pts]
            for i in range(1,len(coords)): d.line((coords[i-1],coords[i]),fill=RED if c[0]=='km' and pts[i][1]<pts[i-1][1] else TEAL,width=5)
            for x,yy in coords: d.ellipse((x-5,yy-5,x+5,yy+5),fill=INK)
            text(200,y+240,start.strftime('%m/%Y'),22,MUTED); d.text((970,y+240),end.strftime('%m/%Y'),font=font(22),fill=MUTED,anchor='rt')
        y+=306
    def zone_map(zones):
        nonlocal y
        if not zones: return
        ensure(350); panel(M,y,W-M,y+320)
        cx=W//2; top=y+32
        d.rounded_rectangle((cx-75,top,cx+75,top+245),radius=45,fill='#8293A5',outline=LINE,width=3)
        for x in (cx-88,cx+65):
            for yy in (top+38,top+177): d.rounded_rectangle((x,yy,x+23,yy+38),radius=6,fill='#26384A')
        d.rounded_rectangle((cx-58,top+60,cx+58,top+96),radius=12,fill='#31485E')
        d.rounded_rectangle((cx-58,top+153,cx+58,top+187),radius=12,fill='#31485E')
        rects={'Frente':(cx-62,top+7,cx+62,top+36),'Traseira':(cx-62,top+209,cx+62,top+238),'Lateral esquerda':(cx-73,top+82,cx-54,top+169),'Lateral direita':(cx+54,top+82,cx+73,top+169),'Tejadilho':(cx-43,top+100,cx+43,top+147),'Vidros':(cx-57,top+61,cx+57,top+95)}
        for z in set(zones):
            if z in rects: d.rounded_rectangle(rects[z],radius=8,outline=AMBER,width=5)
            if z=='Vidros': d.rounded_rectangle((cx-57,top+154,cx+57,top+186),radius=8,outline=AMBER,width=5)
        text(M+24,y+35,'Vista superior',26,MUTED,True)
        text(M+24,y+72,'Frente ↑',23,MUTED)
        text(M+24,y+259,'A amarelo: zonas suspeitas · restantes zonas não avaliadas',22,AMBER)
        y+=340
    items = compact_blocks(items, show_investigation=show_investigation)
    # The first OCR-matched photo goes in the header; never repeat it below.
    for b in list(items):
        if b['title']=='Fotografias públicas' and b['images']:
            pic, label=b['images'].pop(0)
            model=(pic,join(label,'identidade indicativa'),'')
            if not b['images']: items.remove(b)
            break
    new(True)
    for b in items:
        current=''
        heading(b['title']); current=b['title']
        if b['chart']: chart(b['chart'])
        if b.get('price_chart'): chart(b['price_chart'])
        if b.get('zone_map'): zone_map(b['zone_map'])
        for label,v in b['rows']: item(label,v)
        for pic,label in b['images']:
            pic=pic.copy(); pic.thumbnail((W-2*M-40,530)); ensure(pic.height+130); im.paste(pic,((W-pic.width)//2,y)); y+=pic.height+10; y=lines(M,y,label,W-2*M,25,MUTED)+18
        if b['note']:
            ensure(125); y=lines(M+8,y,b['note'],W-2*M-16,23,MUTED)+20
        y+=18
    if not items and name=='Consulta automóvel': y=lines(M,y,empty_message(provider),W-2*M,30,MUTED)+20
    finish(); return pages

def compact_blocks(items, *, show_investigation=False):
    """Keep actionable results and flag disputed values at their point of display."""
    disputed_displacement = any(
        label.casefold() == 'cilindrada'
        for block in items
        if block['title'] in ('Validação técnica', 'Divergências de identificação', 'Divergências nos dados')
        for label, _ in block['rows']
    )
    documented = {text for block in items if block['title'] == 'Ficha técnica documental'
                  for label, text in block['rows'] if label == 'Cilindrada'}
    documented_displacement = (next(iter(documented)) if len(documented) == 1 else '')
    if not re.fullmatch(r'[1-9][0-9]{0,4} cm³', documented_displacement):
        documented_displacement = ''
    compact = []
    for block in items:
        title = block['title']
        if title in ('Fontes da investigação', 'Fontes mecânicas', 'Ligações dos registos públicos', 'Fontes de carregamento') or (title == 'Estado da investigação' and not show_investigation):
            continue
        rows = block['rows']
        if title == 'Ficha técnica':
            has_power = any(label == 'Potência' for label, _ in rows)
            rows = [(label, text) for label, text in rows if label != 'Versão possível'
                    and (label != 'Potência (kW)' or not has_power)]
            for index, (label, text) in enumerate(rows):
                if label != 'Cilindrada':
                    continue
                if documented_displacement:
                    rows[index] = (label, documented_displacement + ' · Documento associado')
                elif disputed_displacement or documented:
                    rows[index] = (label, 'Por confirmar no DUA')
        elif title == 'Custos estimados' and any(label == '6 L/100 km' for label, _ in rows):
            rows = [(label, text) for label, text in rows if label not in ('5 L/100 km', '8 L/100 km')]
        elif title == 'Avaliação de compra':
            rows = [(label, text) for label, text in rows if label != 'Cobertura']
        if rows or block['images']:
            compact.append(dict(block, rows=rows))
    return compact


def independent_pdf_blocks(analysis, history, photos):
    # Protected provider data and any report derived from it are deliberately
    # absent. Recall matches may have used the provider's make/model.
    independent = {key: history[key] for key in (
        'identity_conflict', 'auction', 'mot', 'vin_web', 'vpic', 'documents',
        'document_specs', 'assisted_checks', 'battery_rows', 'personal_observations', 'archived_facts', 'import_budget', 'document_inspections', 'pt_claims', 'query_changes', 'charging_profile', 'charging_reference', 'charging_links', 'european_market', 'finance', 'mechanical',
    ) if key in history}
    if history.get('recalls'):
        independent['recalls'] = {key: history['recalls'][key] for key in ('status', 'consulted')
                                  if key in history['recalls']}
    independent['purchase_review'] = evidence_report.assessment(analysis, independent, photos)
    # Keep the recall status in coverage, without rendering model matches.
    if history.get('recalls_independent') and not history.get('identity_conflict'):
        independent['recalls'] = history['recalls']
    else:
        independent.pop('recalls', None)
    return blocks({}, analysis, '', history=independent, photos=photos)
