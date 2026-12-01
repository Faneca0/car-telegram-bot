"""Consolidated evidence for Telegram and PDF without new external lookups."""
from collections import defaultdict
from datetime import date
from urllib.parse import urlsplit

from history_sources import day, clean


def chronology(analysis, history, photos):
    entries = {}

    def add(stamp, event, source, confidence, km=None, price=None):
        stamp = day(stamp)
        if stamp and source:
            entries[(stamp, event, source, confidence, km, price)] = None

    for reading in analysis.get('timeline', []):
        add(reading.get('date'), 'Odómetro', clean(reading.get('source'), 60),
            'verificado' if reading.get('verified') else 'candidato', reading.get('mileage'))
    mot = history.get('mot') or {}
    for test in mot.get('tests', []):
        result = {'PASSED': 'Aprovado', 'FAILED': 'Reprovado'}.get(test.get('result'))
        if result:
            add(test.get('date'), 'Inspeção ' + result.lower(), 'DVSA MOT',
                'VIN repetido pela fonte' if mot.get('vin_echo') else 'registo devolvido pela fonte',
                test.get('km'))
    for lot in (history.get('auction') or {}).get('lots', []):
        label = 'Leilão' + (' · ' + lot['damage'] if lot.get('damage') else '')
        add(lot.get('date'), label, clean(lot.get('platform'), 60), 'declaração do lote')
    for item in (history.get('vin_web') or {}).get('records', []):
        source = urlsplit(item.get('url', '')).hostname or ''
        add(item.get('date'), clean(item.get('category'), 30), source,
            'menção pública pelo VIN', item.get('km'), item.get('price_eur'))
    for item in photos.get('listings', []):
        add(item.get('date'), 'Anúncio', clean(item.get('source'), 60),
            'valor anunciado', item.get('km'), item.get('price'))
    return sorted(entries, key=lambda row: row[:4], reverse=True)


def battery_measurement(text, kind, identifier, evidence):
    """Accept only one explicit measured value attached to a uniquely matched VIN."""
    import re
    from analyzer import VIN_LABEL, _date

    identified = {m.group(1).upper() for m in VIN_LABEL.finditer(text)}
    linked = identifier if kind == 'VIN' else evidence.get('vin')
    if not linked or identified != {linked}:
        return None
    measurements = set()
    for line in text.splitlines():
        match = re.fullmatch(
            r'\s*(?:SOH|State of Health|Estado de saúde da bateria)\s+'
            r'(?:medido|measured)\s*[:=]\s*(\d{1,3}(?:[.,]\d{1,2})?)\s*%\s*',
            line, re.I,
        )
        if match:
            measurements.add(float(match.group(1).replace(',', '.')))
    dates = {_date(value) for value in re.findall(
        r'(?im)^\s*(?:data (?:do teste|da medição)|test date|measurement date)\s*[:=]\s*'
        r'(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\s*$', text)}
    if len(measurements) != 1 or len(dates) != 1:
        return None
    value, stamp = next(iter(measurements)), next(iter(dates))
    if stamp and date(1990, 1, 1) <= stamp <= date.today() and 0 <= value <= 100:
        return {'linked_vin': linked, 'percent': value, 'date': stamp.isoformat()}
    return None


def mechanical_mileage(analysis, profile):
    if any(item.get('code') in ('SAME_DAY_CONFLICT', 'IDENTITY_CONFLICT')
           for item in analysis.get('alerts', ())):
        return None
    rows = [(day(item.get('date') or item.get('event_date')), item['mileage'])
            for item in analysis.get('timeline', ()) if type(item.get('mileage')) is int]
    latest_day = max((stamp for stamp, _ in rows if stamp), default=None)
    if latest_day:
        values = {km for stamp, km in rows if stamp == latest_day}
        return next(iter(values)) if len(values) == 1 else None
    km = profile.get('km')
    return km if type(km) is int and 0 <= km <= 1_000_000 else None


DAMAGE_CHECKS = {
    'frontal': ('Dano frontal', 'Verificar fixações da frente, alinhamento, faróis e arrefecimento.'),
    'traseiro': ('Dano traseiro', 'Verificar fecho da bagageira, folgas dos painéis, luzes e piso da bagageira.'),
    'lateral': ('Dano lateral', 'Verificar fechos, folgas, vedantes e soleiras no lado indicado.'),
    'mecanico': ('Dano mecânico', 'Pedir o diagnóstico e o comprovativo da reparação. Confirma o componente afetado.'),
    'vandalismo': ('Vandalismo', 'Comparar a descrição com as fotografias e pedir comprovativos da reparação.'),
    'inundação': ('Inundação', 'Pedir o relatório e verificar vestígios de água, corrosão e falhas elétricas em oficina.'),
    'incêndio': ('Incêndio', 'Pedir a peritagem e verificar a cablagem e componentes expostos ao calor.'),
    'granizo': ('Granizo', 'Conferir teto, capô e painéis à luz natural e pedir o comprovativo da reparação.'),
    'capotamento': ('Capotamento', 'Pedir a peritagem e verificar alinhamento, pontos de fixação e sistemas de retenção.'),
    'perda total': ('Perda total', 'Pedir a declaração de perda total, o estado atual do registo e a documentação da reparação.'),
    'estrutural': ('Danos estruturais', 'Pedir medições de geometria e documentação da reparação numa inspeção independente.'),
}
DAMAGE_ALIASES = {
    'front end': 'frontal', 'rear end': 'traseiro', 'traseira': 'traseiro', 'side': 'lateral',
    'mechanical': 'mecanico', 'vandalism': 'vandalismo',
    'flood': 'inundação', 'water flood': 'inundação', 'inundacao': 'inundação',
    'burn': 'incêndio', 'fire': 'incêndio', 'incendio': 'incêndio', 'hail': 'granizo',
    'rollover': 'capotamento', 'total loss': 'perda total', 'perda total': 'perda total',
    'structural damage': 'estrutural', 'dano estrutural': 'estrutural', 'danos estruturais': 'estrutural',
}


def damage_checks(history, photos):
    from eu_market import normalized

    findings = defaultdict(set)

    def add(source, values):
        for value in values:
            label = normalized(value)
            category = DAMAGE_ALIASES.get(label, label)
            if category in DAMAGE_CHECKS:
                findings[category].add(source)

    auction = history.get('auction') or {}
    if auction.get('status') == 'ok':
        for lot in auction.get('lots', ()):
            add('Arquivo de leilões', (lot.get('damage'), lot.get('secondary'), lot.get('loss')))
    web = history.get('vin_web') or {}
    if web.get('status') in ('ok', 'partial'):
        for record in web.get('records', ()):
            add('Pesquisa pública por VIN', (record.get('damage'),))
    if photos.get('status') in ('ok', 'partial'):
        for listing in photos.get('listings', ()):
            add('Anúncios por matrícula', (listing.get('damage'), listing.get('loss')))
    return [(DAMAGE_CHECKS[key][0] + ' · declaração',
             ', '.join(sorted(sources)) + '. ' + DAMAGE_CHECKS[key][1])
            for key, sources in sorted(findings.items())]


def evidence_levels(analysis, history, photos):
    rows = []
    mot = history.get('mot') or {}
    if (mot.get('status') == 'ok' and mot.get('tests')
            and (mot.get('vin_echo') is True or mot.get('lookup_kind') == 'registration')):
        rows.append(('Fonte oficial · DVSA', 'Inspeções associadas pelo VIN devolvido ou por consulta direta da matrícula britânica.'))
    observations = analysis.get('odometer_evidence', analysis.get('timeline', ()))
    if any(item.get('identity_matched') is True and item.get('method') in ('pdf_text', 'ocr')
           for item in observations) or history.get('document_specs') or history.get('pt_claims'):
        rows.append(('Documento associado', 'Dados extraídos de documentos associados. A autenticidade depende do original.'))
    if photos.get('status') in ('ok', 'partial'):
        if photos.get('listings'):
            rows.append(('Declaração comercial', 'Preços, quilometragens e danos descritos nos anúncios disponíveis.'))
        if photos.get('photos'):
            rows.append(('Fotografia com coincidência por OCR', 'A matrícula lida coincide. A identificação da imagem requer confirmação.'))
    return rows


def provenance_checks(history, photos):
    from document_specs import FIELDS, normalize

    document = dict(history.get('document_specs', ()))
    first = day(document.get(FIELDS['first_registration'][0]))
    portuguese = day(document.get(FIELDS['portuguese_registration'][0]))
    first_country = normalize('first_country', document.get(FIELDS['first_country'][0]) or '')
    previous = normalize('previous_country', document.get(FIELDS['previous_country'][0]) or '')
    public = (photos.get('technical_evidence') or {}) if photos.get('status') in ('ok', 'partial') else {}
    origins = set(public.get('origin') or ())
    announced = {country for value in public.get('origin_country', ())
                 if (country := normalize('previous_country', value))}
    rows = []
    if first and portuguese and first < portuguese:
        elapsed = (date.fromisoformat(portuguese) - date.fromisoformat(first)).days
        rows.append(('Intervalo entre matrículas documentadas',
                     f'{elapsed} dias entre {first} e {portuguese}. Confirma as datas nos originais.'))
    if first_country and previous and first_country != previous:
        rows.append(('Países indicados em etapas diferentes',
                     f'Primeira matrícula em {first_country}. Proveniência imediata indicada: {previous}.'))
    if previous and announced and previous not in announced:
        rows.append(('Proveniência anunciada divergente',
                     f'Anúncio: {", ".join(sorted(announced))}. Documento anterior: {previous}.'))
    elif len(announced) > 1:
        rows.append(('Proveniências diferentes nos anúncios', ', '.join(sorted(announced))))
    if {'Nacional', 'Importado'} <= origins:
        rows.append(('Origem divergente nos anúncios', 'Há declarações de origem nacional e de importação.'))
    foreign_first = first_country and first_country not in {'PT', 'Portugal'}
    if 'Nacional' in origins and foreign_first:
        rows.append(('Origem anunciada por esclarecer',
                     f'Anunciado como nacional. O documento indica primeira matrícula em {first_country}.'))
    return rows


def accident_history(history, photos):
    import vin_international

    events = []
    anchors = set()
    for value in history.get('pt_claims', ()):
        if (stamp := day(value)):
            anchors.add(stamp)
            events.append((stamp, 'Sinistro · documento associado',
                           'Data indicada em declaração de seguro ou peritagem. Confirma o original.'))
    auction = history.get('auction') or {}
    if auction.get('status') == 'ok':
        for lot in auction.get('lots', ()):
            if not any(lot.get(key) for key in ('damage', 'secondary', 'loss')):
                continue
            stamp = day(lot.get('date'))
            if stamp:
                anchors.add(stamp)
            detail = ' · '.join(filter(None, (clean(lot.get('platform'), 30),
                clean(lot.get('location'), 100), clean(lot.get('damage'), 80),
                clean(lot.get('secondary'), 80),
                f"Perda declarada: {clean(lot['loss'], 80)}" if lot.get('loss') else '',
                f"{lot['km']:,} km".replace(',', ' ') if type(lot.get('km')) is int else '')))
            events.append((stamp or '', 'Dano declarado · arquivo de leilão', detail))
    web = history.get('vin_web') or {}
    advertisements = []
    if web.get('status') in ('ok', 'partial'):
        for record in web.get('records', ()):
            url = record.get('url')
            kind = vin_international.category(url)
            stamp = day(record.get('date'))
            if kind == record.get('category') == 'Leilão' and record.get('damage'):
                if stamp:
                    anchors.add(stamp)
                events.append((stamp or '', 'Dano declarado · leilão público por VIN',
                               f"{clean(record['damage'], 80)} · {url}"))
            elif stamp and kind == record.get('category') == 'Anúncio':
                advertisements.append((stamp, record))
    if photos.get('status') in ('ok', 'partial'):
        for item in photos.get('listings', ()):
            declared = [clean(item[key], 80) for key in ('damage', 'loss') if item.get(key)]
            if declared:
                events.append((day(item.get('date')) or '', 'Dano declarado · anúncio por matrícula',
                               ' · '.join(filter(None, (clean(item.get('source'), 60), *declared)))))
    rows = [(label, ' · '.join(filter(None, (stamp, detail))))
            for stamp, label, detail in sorted(set(events), reverse=True)[:8]]
    later = [item for item in advertisements if any(anchor < item[0] for anchor in anchors)]
    if later:
        stamp, record = min(later, key=lambda item: (item[0], item[1]['url']))
        prior = max(anchor for anchor in anchors if anchor < stamp)
        elapsed = (date.fromisoformat(stamp) - date.fromisoformat(prior)).days
        amounts = []
        for field, unit in (('km', 'km anunciados'), ('price_eur', '€ pedidos')):
            if type(record.get(field)) is int:
                amounts.append(f'{record[field]:,} {unit}'.replace(',', ' '))
        rows.append(('Reaparecimento em anúncio por VIN',
                     ' · '.join([f'{stamp} · {elapsed} dias após o registo de {prior}', *amounts, record['url']])))
        rows.append(('Reparação por esclarecer',
                     'Pedir peritagem, faturas e fotografias da reparação, e confirmar o estado numa inspeção independente.'))
    return rows


def assessment(analysis, history, photos, provider=None, report=""):
    timeline = chronology(analysis, history, photos)
    rows = []
    for stamp, event, source, confidence, km, price in timeline[:12]:
        details = [event, source, confidence]
        if km is not None:
            details.append(f'{km:,} km'.replace(',', ' '))
        if price is not None:
            details.append(f'{price:,} € anunciados'.replace(',', ' '))
        rows.append((stamp, ' · '.join(details)))
    risks = [a['message'] for a in analysis.get('alerts', [])
             if a['code'] != 'COVERAGE_GAP' and a.get('severity') != 'info'][:4]
    readings = defaultdict(dict)
    for stamp, event, source, confidence, km, _ in timeline:
        if type(km) is int and (event == 'Odómetro' or source == 'DVSA MOT'):
            # DVSA-derived timeline rows and DVSA inspection rows are the same source.
            name = 'DVSA MOT' if source.upper().startswith('DVSA') else source
            readings[stamp].setdefault(name, set()).add(km)
    divergent = [stamp for stamp, sources in readings.items()
                 if len(sources) > 1 and len(set.union(*sources.values())) > 1]
    if divergent:
        risks.append('Quilometragens diferentes entre fontes na mesma data: ' + ', '.join(divergent[:3]) + '.')
    if history.get('identity_conflict'):
        risks.insert(0, 'Identificadores incompatíveis. Confirma a matrícula e o VIN no DUA.')
    for title, items, _ in (history.get('mechanical') or {}).get('sections', ()):
        if title == 'Identificação mecânica' and any('suspensa' in label for label, _ in items):
            risks.append('A identificação mecânica precisa de confirmação antes de avaliar as despesas.')
    lots = (history.get('auction') or {}).get('lots', [])
    if any(lot.get('damage') for lot in lots):
        risks.append('Existe uma declaração de dano num lote. Pede o relatório e inspeciona as zonas indicadas.')
    if any(record.get('damage') for record in (history.get('vin_web') or {}).get('records', [])):
        risks.append('Há uma menção pública de dano pelo VIN. Confirma no anúncio original e numa inspeção.')
    scope = []
    source_results = [('Identificação PT', provider), ('Anúncios PT', photos)]
    source_results += [(label, history.get(key)) for key, label in (
        ('recalls', 'RappelConso'), ('auction', 'Arquivo de leilões'), ('mot', 'DVSA MOT'),
        ('vin_web', 'Pesquisa internacional por VIN'), ('vpic', 'NHTSA vPIC'),
    )]
    statuses = {
        'ok': 'consulta concluída', 'not_found': 'consulta sem resultados',
        'partial': 'resultados parciais', 'disabled': 'desativada',
        'not_configured': 'acesso não configurado', 'missing_credentials': 'credenciais em falta',
        'timeout': 'tempo de resposta excedido', 'communication_error': 'erro de comunicação', 'quota': 'limite de consultas atingido',
        'rate': 'limite temporário', 'auth': 'exige acesso autorizado',
        'unauthorized': 'exige acesso autorizado', 'no_identity': 'sem VIN independente',
        'identity_conflict': 'identidade divergente', 'limit': 'limite de consultas atingido',
        'unavailable': 'fonte indisponível', 'invalid_response': 'resposta não validada',
    }
    for label, result in source_results:
        if result:
            status = statuses.get(result.get('status'), 'estado não apurado')
            records = [result[key] for key in ('records', 'lots', 'tests', 'listings', 'photos') if key in result]
            if result.get('status') == 'ok' and records and not any(records):
                status = 'consulta sem registos utilizáveis'
            stamp = day(result.get('consulted'))
            scope.append((label, status + (f' · {stamp}' if stamp else '')))
    for attempt in (history.get('vin_web') or {}).get('attempts', [])[1:]:
        scope.append((attempt['source'], statuses.get(attempt['status'], 'estado não apurado')))
    from visual_report import market_values, section_map
    market = market_values(report)
    price = None
    if market and int(market.group(3)) >= 5 and not history.get('identity_conflict'):
        for line in section_map(report).get('3', '').splitlines():
            if line.startswith('Preço pedido:') and ' da faixa.' in line:
                price = line.removeprefix('Preço pedido: ').rstrip('.') + ' de preços anunciados.'
                break
    counts = {
        'Odómetro verificado': sum(bool(e.get('verified')) for e in analysis.get('timeline', [])),
        'Inspeções DVSA': len((history.get('mot') or {}).get('tests', [])),
        'Lotes de arquivo': len(lots),
        'Fotografias com matrícula coincidente por OCR': len(photos.get('photos', [])),
    }
    strengths = [f'{label}: {amount}' for label, amount in counts.items() if amount]
    agreeing = sum(len(sources) > 1 and len(set.union(*sources.values())) == 1
                   for sources in readings.values())
    if agreeing:
        strengths.append(f'{agreeing} datas com leituras coincidentes entre fontes identificadas.')
    recommendation = (
        'Esclarece as divergências antes de negociar.' if risks else
        'A decisão depende da inspeção independente e da documentação do vendedor.'
    )
    from eu_market import normalized
    decoded = history.get('vpic') or {}
    advertised = (photos.get('technical_evidence') or {}).get('vehicle_type', ()) if photos.get('status') in ('ok', 'partial') else ()
    types = {normalized(value) for value in advertised if value}
    decoded_type = (decoded.get('specs') or {}).get('vehicle_type') if decoded.get('status') == 'ok' else None
    if decoded_type:
        types.add(normalized(decoded_type))
    motorcycle = bool(types) and types <= {'moto', 'motociclo', 'motorcycle'}
    identity_conflict = history.get('identity_conflict') or any(
        alert.get('code') == 'IDENTITY_CONFLICT' for alert in analysis.get('alerts', ())
    )
    motorcycle_checks = []
    if motorcycle and not identity_conflict:
        motorcycle_checks = [
            ('Transmissão', 'Confirmar tensão e desgaste da corrente, pinhão e cremalheira, ou o estado da correia ou cardã.'),
            ('Pneus, suspensão e travões', 'Conferir data e desgaste dos pneus, fugas na forquilha, folgas e desgaste dos discos. Verificar o ABS quando equipado.'),
            ('Quadro e direção', 'Pedir uma inspeção ao alinhamento e às folgas da direção. Observar marcas nos batentes, manetes, peseiras e tampas.'),
            ('Test-drive', 'Se autorizado, avaliar vibrações, engrenamento e travagem em condições seguras.'),
        ]
    return {
        'timeline': rows, 'risks': risks, 'strengths': strengths, 'sources': scope,
        'motorcycle_checks': motorcycle_checks,
        'provenance_checks': [] if identity_conflict else provenance_checks(history, photos),
        'accident_history': [] if identity_conflict else accident_history(history, photos),
        'damage_checks': [] if identity_conflict else damage_checks(history, photos),
        'evidence_levels': [] if identity_conflict else evidence_levels(analysis, history, photos),
        'recommendation': recommendation, 'price': price,
        'coverage': f'{len(timeline)} registos datados consolidados · '
                    f'{sum(bool(result) and result.get("status") in ("ok", "partial", "not_found") for _, result in source_results)}'
                    f'/{len(source_results)} fontes incluídas devolveram resposta',
        'limitations': 'A cobertura depende dos registos acessíveis. Confirma inspeções, manutenção, sinistros, furtos e encargos com o vendedor ou a entidade competente.',
    }


def sections(review):
    purchase = [('Cobertura', review['coverage'])]
    purchase.extend(('Evidência disponível', text) for text in review['strengths'])
    purchase.extend(('A verificar', text) for text in review['risks'])
    if review['price']:
        purchase.append(('Preço pedido', review['price']))
    purchase.append(('Recomendação', review['recommendation']))
    return [
        ('Cronologia consolidada', review['timeline'], ''),
        ('Avaliação de compra', purchase, review['limitations']),
        ('Histórico de acidentes e danos', review.get('accident_history', []),
         'As datas de anúncios e lotes são datas de publicação ou leilão. Uma nova publicação não comprova reparação.'),
        ('Verificações dirigidas · danos declarados', review.get('damage_checks', []),
         'As declarações pedem confirmação documental e inspeção. Podem referir o mesmo acontecimento.'),
        ('Avaliação de compra · motociclo', review.get('motorcycle_checks', []), 'Verificações gerais a confirmar no veículo.'),
        ('Percurso de matrícula', review.get('provenance_checks', []),
         'A primeira matrícula e a proveniência imediata podem corresponder a etapas diferentes.'),
        ('Qualidade das evidências', review.get('evidence_levels', []), 'O alcance de cada fonte depende dos registos devolvidos.'),
        ('Fontes da investigação', review['sources'], 'Relatório de ' + date.today().isoformat()),
    ]


def market_input(vehicle, analysis, history, *, profile_key):
    """Return a coherent independent identity and a usable mileage reference."""
    from document_specs import FIELDS
    from eu_market import FUEL_CODES, normalized

    if history.get('identity_conflict') or any(
        alert.get('code') == 'IDENTITY_CONFLICT' for alert in analysis.get('alerts', ())
    ):
        return {}, ''
    docs = dict(history.get('document_specs', []))
    doc_fields = {key: docs.get(FIELDS[key][0]) for key in ('make', 'model', 'fuel', 'first_registration', 'displacement')}
    if 'Documentos associados divergem' in doc_fields.values():
        return {}, ''
    first = day(doc_fields['first_registration'])
    if all(doc_fields[key] for key in ('make', 'model', 'fuel')) and first:
        specs = {key: doc_fields[key] for key in ('make', 'model', 'fuel')}
        specs['year'] = int(first[:4])
        displacement = (doc_fields['displacement'] or '').split()
        if displacement and displacement[0].isdigit():
            specs['engine_size'] = int(displacement[0])
        basis = 'Identificação documental · ano da primeira matrícula'
    else:
        decoder = history.get('vpic') or {}
        specs = decoder.get('specs') if decoder.get('status') == 'ok' else None
        if not specs and str(vehicle.get('specs_source', '')).startswith('NHTSA vPIC'):
            specs = vehicle
        specs = {key: (specs or {}).get(key) for key in (
            'make', 'model', 'year', 'fuel', 'engine_code', 'engine_size', 'version',
        )}
        basis = 'Descodificação indicativa vPIC · ano-modelo'
        if any(doc_fields[key] and specs.get(key) and normalized(doc_fields[key]) != normalized(specs[key])
               for key in ('make', 'model')):
            return {}, ''
        if (doc_fields['fuel'] and specs.get('fuel') and
                FUEL_CODES.get(normalized(doc_fields['fuel'])) != FUEL_CODES.get(normalized(specs['fuel']))):
            return {}, ''

    profile = vehicle.get(profile_key) or {}
    if not isinstance(profile, dict):
        profile = {}
    if any(profile.get(key) and specs.get(key) and normalized(profile[key]) != normalized(specs[key])
           for key in ('make', 'model')):
        return {}, ''
    declared_date = day(profile.get('declared_on'))
    if (declared_date and 0 <= (date.today() - date.fromisoformat(declared_date)).days <= 365
            and type(profile.get('km')) is int and 0 <= profile['km'] <= 1_000_000):
        specs['km'] = profile['km']
        return specs, basis + ' · quilometragem declarada em ' + declared_date

    timeline = analysis.get('odometer_evidence', analysis.get('timeline', ()))
    dates = defaultdict(set)
    for reading in timeline:
        stamp = day(reading.get('date'))
        km = reading.get('mileage')
        if (stamp and reading.get('identity_matched') and type(km) is int and 0 <= km <= 1_000_000
                and 0 <= (date.today() - date.fromisoformat(stamp)).days <= 365):
            dates[stamp].add(km)
    if dates:
        latest = max(dates)
        if len(dates[latest]) == 1:
            specs['km'] = next(iter(dates[latest]))
            return specs, basis + ' · leitura associada de ' + latest
    return specs, basis
