"""Read mechanical evidence, resolve candidates and build independent dossier sections."""
from collections import defaultdict
from contextlib import closing
from datetime import date
import json
import re

import buyer_checks
import document_specs
import mechanical_catalogue as catalog
import technical_catalogues
from eu_market import FUEL_CODES, normalized, stamp
from portugal_costs import money, number


def operation(value):
    key = '_'.join(normalized(value).split())
    return key if key in buyer_checks.OPERATIONS else None


def model_name(make, value):
    name = normalized(value)
    if make == 'kia' and name in ('e niro', 'niro ev'):
        return 'niro'
    if make == 'mazda' and name == 'mazda 3':
        return 'mazda3'
    return name


def technical_data(rows, local):
    evidence = dict(rows)
    doc = {key: evidence[label] for key, (label, _) in document_specs.FIELDS.items() if label in evidence}
    keys = ('make', 'model', 'engine_code', 'generation', 'displacement', 'power', 'fuel',
            'gearbox_code', 'gearbox', 'production_date', 'first_registration', 'variant_version',
            'commercial_version', 'model_year')
    conflicts = [document_specs.FIELDS[key][0] for key in keys
                 if doc.get(key) == 'Documentos associados divergem']
    first = stamp(doc.get('first_registration'))
    production = stamp(doc.get('production_date'))
    doc_fuel = FUEL_CODES.get(normalized(doc.get('fuel')))
    base_fuel = FUEL_CODES.get(normalized(local.get('fuel')))
    doc_cc = catalog.number(str(doc.get('displacement', '')).split(' ')[0])
    base_cc = catalog.number(local.get('engine_size'))
    doc_kw = catalog.number(str(doc.get('power', '')).split(' ')[0])
    base_kw = catalog.number(local.get('power_kw'))
    doc_make, base_make = catalog.brand(doc.get('make')), catalog.brand(local.get('make'))
    make = doc_make or base_make
    doc_year, base_year = catalog.number(doc.get('model_year')), catalog.number(local.get('model_year') or local.get('year'))
    comparisons = {
        'make': (doc_make, base_make),
        'model': (model_name(make, doc.get('model')), model_name(make, local.get('model'))),
        'model_year': (doc_year, base_year),
        'fuel': (doc_fuel, base_fuel),
        'displacement': (doc_cc, base_cc),
        'power': (doc_kw, base_kw),
        'engine_code': (normalized(doc.get('engine_code')), normalized(local.get('engine_code'))),
    }
    for key, (a, b) in comparisons.items():
        precision = {'displacement': 5, 'power': 2}.get(key)
        if a and b and (abs(a - b) > precision if precision is not None else a != b):
            conflicts.append(document_specs.FIELDS[key][0])
    if first and production and production > first:
        conflicts.append('Produção posterior à primeira matrícula')
    fuel = doc_fuel or base_fuel
    gearbox = normalized(doc.get('gearbox') or local.get('transmission'))
    gearbox = {'manual': 'manual', 'automatic': 'automatic', 'automatica': 'automatic',
               'automatico': 'automatic', 'cvt': 'automatic', 'dsg': 'automatic'}.get(gearbox)
    model = normalized(doc.get('model') or local.get('model'))
    if make == 'mazda':
        model = model_name(make, model)
    if make == 'bmw':
        model = re.sub(r'^([3456]) series$', r'serie \1', model)
    data = dict(make=make, model=model,
                cc=doc_cc if doc_cc is not None else base_cc,
                kw=doc_kw if doc_kw is not None else base_kw,
                fuel=fuel, gearbox=gearbox, first=first, production=production,
                year=production.year if production else None,
                model_year=doc_year or base_year,
                engine_code=normalized(doc.get('engine_code') or local.get('engine_code')),
                documentary_engine=normalized(doc.get('engine_code')),
                gearbox_code=normalized(doc.get('gearbox_code')), generation=normalized(doc.get('generation')),
                version=normalized(doc.get('commercial_version') or local.get('version')),
                variant_version=normalized(doc.get('variant_version')),
                origin=normalized(doc.get('first_country') or doc.get('previous_country')))
    return doc, data, list(dict.fromkeys(conflicts))


def compatible(row, data):
    for key in ('fuel', 'gearbox', 'generation', 'engine_code', 'gearbox_code'):
        if row[key] and data[key] and normalized(row[key]) != normalized(data[key]):
            return False
    if row['cc'] and data['cc'] and abs(row['cc'] - data['cc']) > 5:
        return False
    if row['kw'] and data['kw'] and abs(row['kw'] - data['kw']) > 2:
        return False
    if data['year'] and ((row['year_from'] and data['year'] < row['year_from'])
                         or (row['year_to'] and data['year'] > row['year_to'])):
        return False
    if row['year_from'] and data['model_year'] and data['model_year'] + 1 < row['year_from']:
        return False
    if row['year_from'] and data['first'] and data['first'].year < row['year_from']:
        return False
    return True


def scoped_family(row, data):
    if not row['family']:
        return False
    version_code = normalized(row['version'])
    if data['documentary_engine'] and normalized(row['engine_code']) == data['documentary_engine']:
        return True
    if version_code and version_code in (data['version'], data['variant_version']):
        return True
    if row['make'] == 'tesla' and data['fuel'] == 'electric':
        return True
    return (data['generation'] and normalized(row['generation']) == data['generation']
            and data['cc'] and row['cc'] and data['fuel'] == row['fuel'])


def stellantis_candidate(data):
    if data['make'] not in {'peugeot', 'citroen', 'opel', 'ds', 'fiat'}:
        return None
    reference = data['first'] or data['production']
    year = reference.year if reference else None
    if (data['make'] != 'fiat' and data['cc'] in (999, 1199)
            and data['fuel'] in ('petrol', 'hybrid', 'plug-in') and (not year or year >= 2012)):
        return 'PureTech EB'
    if data['cc'] == 1499 and data['fuel'] == 'diesel' and (not year or year >= 2017):
        return '1.5 BlueHDi'
    return None


def evidence_from_document(text, identity_matched):
    if not identity_matched:
        return []
    rows = set()
    for line in text[:300000].splitlines():
        match = re.fullmatch(r'\s*(Manutenção efetuada|Orçamento oficina|Avaria documentada)\s*:\s*(.{1,200})\s*',
                             line, re.I)
        if not match:
            continue
        label, body = match.groups()
        values = [value.strip() for value in body.split('|')]
        part = operation(values[0])
        event_date = stamp(values[1]) if len(values) > 1 else None
        if not part or not event_date or event_date > date.today():
            continue
        if label.casefold() == 'manutenção efetuada' and len(values) == 3 and re.fullmatch(r'[0-9]{1,7}', values[2]):
            rows.add(('Manutenção documental', event_date.isoformat(), f'{part}|{int(values[2])}'))
        elif label.casefold() == 'orçamento oficina' and len(values) in (3, 4):
            prices = [number(s, 0, 1_000_000) for s in values[2:]]
            if all(price is not None and price.as_tuple().exponent >= -2 for price in prices):
                low, high = min(prices), max(prices)
                rows.add(('Orçamento documental', event_date.isoformat(), f'{part}|{low:f}|{high:f}'))
        elif label.casefold() == 'avaria documentada' and len(values) == 2:
            rows.add(('Avaria documental', event_date.isoformat(), part))
    return sorted(rows)[:25]


def records(events, today):
    services, quotes, documented = defaultdict(list), defaultdict(list), set()
    for event in events:
        typ = event.get('event_type')
        if typ not in ('Manutenção documental', 'Orçamento documental', 'Avaria documental'):
            continue
        parts = (event.get('details') or '').split('|')
        day = stamp(event.get('event_date'))
        part = operation(parts[0])
        if not day or day > today or not part:
            continue
        if typ == 'Manutenção documental' and len(parts) == 2 and re.fullmatch(r'[0-9]{1,7}', parts[1]):
            services[part].append((day, int(parts[1])))
        elif typ == 'Orçamento documental' and len(parts) == 3:
            low, high = [number(value, 0, 1_000_000) for value in parts[1:]]
            if low is not None and high is not None and low <= high:
                quotes[part].append((day, low, high))
        elif typ == 'Avaria documental' and len(parts) == 1:
            documented.add((day, buyer_checks.OPERATIONS[part]))
    return services, quotes, documented


def describe(row):
    source = f"{row['name']} · {row['reference_date']} · {row['market']}"
    return ' · '.join(filter(None, (row['symptom'], row['consequence'], row['check_text'], row['conditions'],
                                   row['confirmation'], source)))


def build(document_rows, local, stored, *, mileage=None, measured=False, identity_conflict=False,
          today=None, rank=None):
    today = today or date.today()
    doc, data, conflicts = technical_data(document_rows, local)
    if identity_conflict:
        return {'sections': [('Identificação mecânica', [('Identidade incompatível', 'Confirmar VIN e matrícula.')], '')]}
    services, quotes, documented = records(stored, today)
    if not data['make'] and not data['fuel'] and not (services or quotes or documented):
        return {}
    sections, links = [], {}
    identity_rows, findings, plans, costs, reliability = [], [], [], [], []
    quote_ranges = []
    def link(row):
        links[row['name']] = row['url']
    checked, catalogue_names, incompatible = technical_catalogues.specification(doc, today)
    for name in sorted(catalogue_names):
        links[name] = technical_catalogues.SOURCES[name]
    identity_rows.extend(checked)
    if incompatible:
        conflicts.append('Código de motor divergente no catálogo por homologação')
    if conflicts:
        identity_rows.append(('Correspondência suspensa', ', '.join(conflicts)))
    elif data['make'] and data['model']:
        with closing(catalog.connect()) as db:
            variants = db.execute('SELECT v.*, s.name, s.url FROM variant v JOIN source s ON s.id=v.source_id '
                                  'WHERE v.make=? AND v.model=?', (data['make'], data['model'])).fetchall()
            narrowed = [row for row in variants if compatible(row, data)]
            archive = catalog.archive_matches(db, data['make'], data['model'], doc.get('variant_version'))
            if archive:
                links['ADEME · Homologações francesas de 2015'] = catalog.ARCHIVE_SOURCE
                consistent = [row for row in archive
                              if row['kw'] is None or data['kw'] is None or abs(row['kw'] - data['kw']) <= 2]
                for row in consistent[:4]:
                    power = f" · {row['kw']} kW" if row['kw'] is not None else ''
                    identity_rows.append(('Candidato ADEME histórico',
                                          f"{row['version']}{power} · CNIT {row['cnit']}" + archive_figures(row)))
                if not consistent:
                    identity_rows.append(('Potência divergente na ADEME histórica',
                                          'Confirmar a potência e o tipo/variante/versão no documento original.'))

            if not archive and not doc.get('variant_version'):
                period = data['year'] or data['model_year'] or (data['first'].year if data['first'] else None)
                if period and 2000 <= period <= 2015:
                    candidates = catalog.archive_candidates(db, data['make'], data['model'], data['fuel'], data['kw'])
                    if candidates:
                        links['ADEME · Homologações francesas de 2015'] = catalog.ARCHIVE_SOURCE
                    for row in candidates[:4]:
                        identity_rows.append(('Referência possível · catálogo de 2015',
                                              f"{row['version']} · {row['kw']} kW" + archive_figures(row)))

            if data['version']:
                exact = [row for row in narrowed if normalized(row['version']) == data['version']]
                if exact:
                    narrowed = exact
            direct = [row for row in narrowed if scoped_family(row, data)]
            families = {row['family'] for row in direct}
            family_candidates = {row['family'] for row in narrowed if row['family']}
            if not variants or narrowed:
                hint = stellantis_candidate(data)
                if hint:
                    family_candidates.add(hint)
            if data['documentary_engine'] and any(row['engine_code'] for row in variants) and not any(
                    normalized(row['engine_code']) == data['documentary_engine'] for row in narrowed):
                conflicts.append('Código documental incompatível com as versões de motor indexadas')
                identity_rows.append(('Correspondência suspensa', 'Confirmar o código e a versão no catálogo do fabricante.'))
            elif len(families) == 1:
                label = 'Família sugerida pelo anúncio' if local.get('specs_source') == 'Anúncio público associado por matrícula' else 'Família identificada'
                identity_rows.append((label, next(iter(families))))
            elif family_candidates:
                identity_rows.append(('Famílias possíveis', ' / '.join(sorted(family_candidates))))
            if data['documentary_engine']:
                identity_rows.append(('Código documental', doc['engine_code']))
            if not conflicts:
                identity_rows.extend(candidate_rows(narrowed, link))
                if len(families) != 1:
                    identity_rows.append(('Dados para confirmar', 'Código de motor, geração, potência, caixa e tipo/variante/versão no CoC.'))
                for fact in db.execute('SELECT k.*, s.name, s.url, s.reference_date, s.market FROM knowledge k '
                                       'JOIN source s ON s.id=k.source_id WHERE k.make=? OR k.make IS NULL',
                                       (data['make'],)):
                    kind = fact['kind']
                    if kind == 'cost':
                        link(fact)
                        costs.append((fact['component'], f"{money(fact['price_min'])}/hora · {describe(fact)}"))
                    elif applicable(fact, data, family_candidates | families):
                        if kind == 'maintenance' and applies_plan(fact, direct, data):
                            link(fact)
                            plan = plan_text(fact, services, data['first'], mileage, today)
                            if local.get('specs_source') == 'Anúncio público associado por matrícula':
                                plan = f'Aplicável se a identificação anunciada se confirmar. {plan}'
                            plans.append((fact['component'], plan))
                        elif kind == 'maintenance' and fact['edition_year'] and not data['model_year']:
                            note = ('Ano-modelo por confirmar', 'Confirmar o ano-modelo para selecionar o manual de manutenção.')
                            if note not in identity_rows:
                                identity_rows.append(note)
                        elif (kind == 'maintenance' and fact['engine_cc'] and not data['cc']
                              and fact['edition_year'] == data['model_year']):
                            note = ('Cilindrada por confirmar', 'Confirmar a cilindrada para selecionar o plano de manutenção.')
                            if note not in identity_rows:
                                identity_rows.append(note)
                        elif kind in ('breakdown', 'inspection'):
                            link(fact)
                            label = 'Assistências · ADAC' if kind == 'breakdown' else 'Inspeções · TÜV'
                            reliability.append((label, describe(fact)))
                        elif kind in ('problem', 'coverage', 'campaign'):
                            link(fact)
                            problem = 'Problema documentado na família' if fact['family'] else 'Problema documentado no modelo'
                            label = {'problem': problem, 'coverage': 'Cobertura a confirmar',
                                     'campaign': 'Campanha a confirmar'}[kind]
                            findings.append((label, f"{fact['component']} · {describe(fact)}"))
    if services and not plans:
        for code, readings in sorted(services.items()):
            recent = max(stamp for stamp, _ in readings)
            findings.append(('Manutenção indicada em documento associado',
                             f'{buyer_checks.OPERATIONS[code]} · {recent}. Confirmar o intervalo no plano da versão.'))
    for when, name in sorted(documented, reverse=True)[:8]:
        findings.append(('Avaria indicada em documento associado', f'{name} · {when}. Confirmar diagnóstico e reparação.'))
    for component, candidates in sorted(quotes.items()):
        newest = max(stamp for stamp, _, _ in candidates)
        prices = {(low, high) for stamp, low, high in candidates if stamp == newest}
        if len(prices) != 1:
            costs.append((buyer_checks.OPERATIONS[component], 'Orçamentos divergentes na mesma data.'))
            continue
        low, high = next(iter(prices))
        if (today - newest).days <= 90:
            quote_ranges.append((low, high))
        amount = money(low) if low == high else f'{money(low)}–{money(high)}'
        costs.append((buyer_checks.OPERATIONS[component], f'{amount} · {newest} · orçamento associado. Confirmar peças, mão de obra e IVA.'))
    age = (today.year - data['first'].year - ((today.month, today.day) < (data['first'].month, data['first'].day))
           if data['first'] and data['first'] <= today else None)
    checks = buyer_checks.checks(data['fuel'] if not conflicts else None, data['gearbox'] if not conflicts else None,
                                services, conflicts, age, mileage, measured)
    combined = findings + checks
    if rank and combined:
        combined = rank_checks(combined, rank)
    sections.extend([
        ('Identificação mecânica', identity_rows, 'A edição ADEME descreve ofertas francesas. Os códigos candidatos exigem confirmação.'),
        ('Manutenção preventiva', plans, 'O primeiro limite aplicável prevalece. Conferir as condições de serviço na fonte.'),
        ('Verificações antes da compra · mecânica', combined, 'As regras de família e as campanhas têm âmbito próprio.'),
        ('Fiabilidade · dados agregados', reliability, 'Indicadores históricos do grupo observado, sem previsão individual.'),
        ('Referências de oficina · Portugal', costs, 'O orçamento do veículo depende do diagnóstico e da discriminação do serviço.'),
    ])
    if links:
        sections.append(('Fontes mecânicas', list(links.items()), 'As ligações públicas apresentam o âmbito e as condições de cada referência.'))
    return {'sections': [section for section in sections if section[1]], 'links': list(links.items()),
            'quotes': quote_ranges}


def archive_figures(row):
    fields = (('consumption', 'L/100 km em ensaio'), ('co2', 'g CO₂/km em ensaio'),
              ('min_mass', 'kg de massa mínima em ordem de marcha'))
    return ''.join(f' · {row[key]:g} {unit}' for key, unit in fields if row[key] is not None)


def candidate_rows(candidates, link):
    rows = []
    seen = set()
    for row in sorted(candidates, key=lambda item: (item['source_id'] == 'ademe', item['version'] or '')):
        values = (row['version'], row['engine_code'], row['gearbox_code'], f"{row['cc']} cm³" if row['cc'] else None,
                  f"{row['kw']} kW" if row['kw'] is not None else None,
                  {'manual': 'caixa manual', 'automatic': 'caixa automática', 'electric': 'transmissão elétrica'}.get(row['gearbox']))
        label = ' · '.join(filter(None, values))
        if not label or label in seen:
            continue
        seen.add(label)
        link(row)
        rows.append(('Variante possível', f"{label} · {row['name']}"))
        if len(rows) == 4:
            break
    return rows


def applicable(fact, data, families):
    if (fact['model'] and fact['model'] != model_name(data['make'], data['model'])
            or fact['fuel'] and fact['fuel'] != data['fuel']
            or fact['engine_cc'] and data['cc'] and fact['engine_cc'] != data['cc']
            or fact['family'] and fact['family'] not in families):
        return False
    if fact['generation'] and data['generation'] and normalized(fact['generation']) != data['generation']:
        return False
    if fact['market'] == 'US' and data['origin'] not in ('us', 'estados unidos'):
        return False
    lower, upper = stamp(fact['production_from']), stamp(fact['production_to'])
    production = data['production']
    return not ((lower and data['first'] and data['first'] < lower)
                or (production and (lower and production < lower or upper and production > upper)))


def applies_plan(fact, direct, data):
    if fact['edition_year'] and fact['edition_year'] != data['model_year']:
        return False
    if fact['engine_cc'] and fact['engine_cc'] != data['cc']:
        return False
    if fact['gearbox'] and fact['gearbox'] != data['gearbox']:
        return False
    if not fact['generation']:
        return True
    return {(row['family'], row['generation']) for row in direct} == {(fact['family'], fact['generation'])}


def plan_text(plan, services, first, km, today):
    def limits(months, distance):
        values = [f'{months} meses' if months else '', f'{distance:,} km'.replace(',', ' ') if distance else '']
        return ' / '.join(filter(None, values))
    regular = limits(plan['months'], plan['km'])
    initial = limits(plan['first_months'], plan['first_km'])
    interval = f'primeira intervenção {initial}; depois {regular}' if initial else regular
    code = next((key for key, label in buyer_checks.OPERATIONS.items() if label == plan['component']), '')
    history = services.get(code, ())
    newest = max((stamp for stamp, _ in history), default=None)
    last = set((stamp, mileage) for stamp, mileage in history if stamp == newest)
    forecast = ''
    if len(last) == 1:
        previous = next(iter(last))
        if first and previous[0] < first:
            status = 'Intervenção anterior à matrícula indicada · confirmar a data.'
        else:
            status = buyer_checks.maintenance_status(plan, previous, first, km, today)
            forecast = buyer_checks.maintenance_forecast(plan, previous, km, today)
            if forecast:
                forecast = 'Próximo limiar estimado ' + forecast
    elif len(last) > 1:
        status = 'Intervenções divergentes na última data.'
    else:
        status = buyer_checks.maintenance_status(plan, None, first, km, today)
    return ' · '.join(filter(None, (f"{plan['operation']} {interval}", status, forecast, plan['check_text'],
                                  plan['conditions'], f"{plan['name']} · {plan['reference_date']}")))


def rank_checks(rows, ask):
    # Only a permutation of existing evidence is accepted. Model text is never published.
    try:
        keys = list(range(len(rows)))
        answer = json.loads(ask('Ordena verificações de compra pela relevância. Devolve só um array JSON de índices.',
                                {index: text for index, text in enumerate(rows)}))
        if (isinstance(answer, list) and all(type(item) is int for item in answer)
                and sorted(answer) == keys):
            return [rows[index] for index in answer]
    except (ValueError, TypeError, RuntimeError):
        pass
    return rows
