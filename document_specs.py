"""Extract explicit technical fields from an identity-matched local document."""
import re
import unicodedata
from collections import defaultdict
from decimal import Decimal
from datetime import date
from urllib.parse import urlsplit

from analyzer import PLATE_LABEL, VIN, VIN_LABEL, _date
from history_sources import day

# EU registration certificate codes or explicit labels found on CoCs.
FIELDS = {
    'first_registration': ('Primeira matrícula', r'B|primeira matrícula|first registration'),
    'portuguese_registration': ('Matrícula portuguesa desde', r'data da matrícula portuguesa|data da matrícula em Portugal|Portuguese registration date'),
    'previous_country': ('País de proveniência', r'país de proveniência|país da matrícula anterior|previous country of registration|pays de provenance|letztes Zulassungsland|país de procedencia|paese di provenienza|land van herkomst'),
    'transport_quote': ('Transporte orçamentado', r'transporte orçamentado|transporte estimado'),
    'registration_quote': ('Legalização orçamentada', r'legalização orçamentada|legalização estimada'),
    'isv_quote': ('ISV estimado no documento', r'ISV estimado|simulação de ISV'),
    'other_tax_quote': ('IVA adicional e direitos estimados', r'IVA adicional e direitos estimados'),
    'make': ('Marca documental', r'D\.1|marca do veículo'),
    'model': ('Modelo documental', r'D\.3|denominação comercial'),
    'fuel': ('Combustível documental', r'P\.3|tipo de combustível'),
    'variant_version': ('Tipo / variante / versão', r'D\.2|tipo / variante / versão'),
    'approval': ('Homologação', r'K|homologação europeia|EU type approval'),
    'displacement': ('Cilindrada', r'P\.1|cilindrada'),
    'power': ('Potência (kW)', r'P\.2|potência em kW'),
    'co2': ('CO₂ (ciclo não indicado)', r'V\.7'),
    'euro': ('Norma ambiental', r'V\.9|norma EURO'),
    'seats': ('Lotação', r'S\.1|lotação'),
    'battery_gross': ('Capacidade bruta da bateria', r'capacidade bruta da bateria|gross battery capacity'),
    'battery_usable': ('Capacidade utilizável da bateria', r'capacidade utilizável da bateria|usable battery capacity|net battery capacity'),
    'charge_ac': ('Carregamento AC', r'potência máxima de carregamento AC|maximum AC charging power'),
    'charge_dc': ('Carregamento DC', r'potência máxima de carregamento DC|maximum DC charging power'),
    'range_wltp': ('Autonomia WLTP', r'autonomia WLTP|WLTP range'),
    'consumption': ('Consumo elétrico homologado', r'consumo elétrico homologado|certified electric consumption'),
    'co2_wltp': ('CO₂ WLTP', r'CO[₂2] WLTP'),
    'engine_code': ('Código de motor', r'código (?:do|de) motor|engine code|code moteur|motorkennbuchstabe'),
    'generation': ('Geração', r'geração|generation'),
    'commercial_version': ('Versão comercial', r'versão comercial|commercial version'),
    'gearbox_code': ('Código da caixa', r'código da caixa|gearbox code|getriebekennbuchstabe'),
    'gearbox': ('Tipo de caixa', r'tipo de caixa|gearbox type|transmission type'),
    'model_year': ('Ano-modelo', r'ano[- ]modelo|model year|année[- ]modèle'),
    'production_date': ('Data de produção', r'data de (?:produção|fabrico)|production date|date de fabrication'),
    'co2_nedc': ('CO₂ NEDC', r'CO[₂2] NEDC'),
    'fuel_consumption': ('Consumo de combustível homologado', r'consumo de combustível homologado|certified fuel consumption'),
    'particles': ('Partículas homologadas', r'partículas homologadas|certified particles'),
    'electric_range': ('Autonomia em modo elétrico', r'autonomia em modo elétrico|electric-only range'),
    'first_country': ('País da primeira matrícula', r'país da primeira matrícula|first registration country'),
    'co2_cycle': ('Ciclo fiscal CO₂', r'ciclo fiscal CO[₂2]|CO[₂2] tax cycle'),
    'thermal_fuel': ('Combustível do motor térmico', r'combustível do motor térmico|combustion engine fuel'),
    'powertrain': ('Tipo de propulsão', r'tipo de propulsão|powertrain'),
    'import_status': ('Condição para ISV', r'condição para ISV|ISV vehicle status'),
    'vehicle_class': ('Categoria de homologação', r'categoria de homologação|vehicle category'),
    'dav_deadline': ('Termo do prazo da DAV', r'termo do prazo da DAV|DAV filing deadline'),
    'weighted_consumption_cycle': ('Ciclo dos consumos ponderados', r'ciclo dos consumos ponderados|weighted consumption cycle'),
    'approval_date': ('Data de introdução no consumo', r'data de introdução no consumo|admission date'),
    'annual_km': ('Quilometragem anual', r'quilometragem anual|annual distance'),
    'annual_expenses': ('Outras despesas anuais', r'outras despesas anuais|other annual costs'),
    'fuel_tariff': ('Preço do combustível', r'preço do combustível|fuel price per litre'),
    'electric_tariff': ('Tarifa de carregamento', r'tarifa de carregamento|charging price'),
    'resale_1': ('Revenda ao fim de 1 ano', r'revenda ao fim de 1 ano'),
    'resale_3': ('Revenda ao fim de 3 anos', r'revenda ao fim de 3 anos'),
    'resale_5': ('Revenda ao fim de 5 anos', r'revenda ao fim de 5 anos'),
}
CONFLICT = 'Documentos associados divergem'

REGISTRY_FIELDS = {
    'registry_attachment': ('Penhora indicada', r'penhora'),
    'registry_title_reservation': ('Reserva de propriedade indicada', r'reserva de propriedade'),
    'registry_mortgage': ('Hipoteca indicada', r'hipoteca'),
    'registry_seizure': ('Apreensão indicada', r'apreens[aã]o'),
    'registry_pending': ('Pedidos pendentes indicados', r'pedidos pendentes'),
    'registry_theft': ('Anotação de furto ou roubo', r'(?:anota[cç][aã]o de )?furto(?: ou roubo)?|roubo'),
}
FIELDS.update(REGISTRY_FIELDS)

PATTERNS = {key: re.compile(r'\s*(?:' + pattern + r')\s*[:=]\s*(.*?)\s*', re.I)
            for key, (_, pattern) in FIELDS.items()}
NUMERIC = {'displacement': (1, 30000, 'cm³'), 'power': (1, 2000, 'kW'),
           'co2': (0, 1000, 'g/km'), 'co2_wltp': (0, 1000, 'g/km'), 'co2_nedc': (0, 1000, 'g/km'),
           'seats': (1, 100, ''), 'range_wltp': (1, 2000, 'km'),
           'consumption': (1, 100, 'kWh/100 km'), 'fuel_consumption': (0.1, 100, 'L/100 km'),
           'electric_range': (0, 2000, 'km'), 'annual_km': (0, 100000, 'km'),
           'fuel_tariff': (0, 20, '€/L'), 'electric_tariff': (0, 20, '€/kWh')}


BATTERY_METRICS = {
    'battery_gross': (1500, 'kWh'), 'battery_usable': (1500, 'kWh'),
    'charge_ac': (350, 'kW'), 'charge_dc': (1000, 'kW'),
}
ELECTRIC_FIELDS = frozenset((*BATTERY_METRICS, 'range_wltp', 'consumption'))
BUDGET_FIELDS = ('transport_quote', 'registration_quote', 'isv_quote', 'other_tax_quote')
IMPORT_FIELDS = frozenset(('portuguese_registration', 'previous_country'))
COUNTRIES = {
    'Portugal': ('pt', 'portugal'),
    'França': ('fr', 'franca', 'france', 'francia', 'frankreich'),
    'Alemanha': ('de', 'alemanha', 'alemania', 'germany', 'deutschland', 'allemagne', 'germania'),
    'Bélgica': ('be', 'belgica', 'belgium', 'belgique', 'belgie', 'belgien'),
    'Espanha': ('es', 'espanha', 'espana', 'spain', 'espagne', 'spanien'),
    'Itália': ('it', 'italia', 'italy', 'italie', 'italien'),
    'Países Baixos': ('nl', 'paises baixos', 'holanda', 'netherlands', 'nederland', 'pays-bas'),
    'Reino Unido': ('gb', 'uk', 'reino unido', 'united kingdom', 'royaume-uni'),
    'Luxemburgo': ('lu', 'luxemburgo', 'luxembourg', 'luxemburg'),
    'Suíça': ('ch', 'suica', 'switzerland', 'suisse', 'schweiz', 'svizzera'),
    'Áustria': ('at', 'austria', 'osterreich', 'autriche'),
}
COUNTRY_NAMES = {alias: country for country, aliases in COUNTRIES.items() for alias in aliases}


def normalize(key, value):
    if key in REGISTRY_FIELDS:
        from portugal_history import normalized
        return {'sim': 'Sim', 'em vigor': 'Em vigor', 'registada': 'Registada',
                'registado': 'Registado', 'nao': 'Não'}.get(normalized(value.strip()))
    if key in BATTERY_METRICS:
        maximum, unit = BATTERY_METRICS[key]
        match = re.fullmatch(r'([0-9]{1,4}(?:[.,][0-9]{1,2})?)\s*' + unit, value, re.I)
        if match:
            number = Decimal(match.group(1).replace(',', '.'))
            if 0 < number <= maximum:
                return f'{number.normalize():f} {unit}'
    elif key == 'particles':
        if value.casefold() == 'sem comprovativo':
            return 'Sem comprovativo'
        match = re.fullmatch(r'(\d(?:[.,]\d{1,8})?)\s*g/km', value, re.I)
        if match:
            return f"{Decimal(match.group(1).replace(',', '.')).normalize():f} g/km"
    elif key in (*BUDGET_FIELDS, 'annual_expenses', 'resale_1', 'resale_3', 'resale_5'):
        match = re.fullmatch(r'([0-9]{1,7}(?:[.,][0-9]{1,2})?)(?:\s*(?:€|EUR))?', value, re.I)
        if match:
            return f"{Decimal(match.group(1).replace(',', '.')):.2f} €"
    elif key == 'model_year':
        if re.fullmatch(r'[0-9]{4}', value) and 1886 <= int(value) <= 2100:
            return value
    elif key in NUMERIC:
        lo, hi, unit = NUMERIC[key]
        match = re.fullmatch(r'(\d{1,6}(?:[.,]\d{1,4})?)(?:\s*' + re.escape(unit) + r')?' if unit
                             else r'(\d{1,3})', value, re.I)
        if match:
            number = float(match.group(1).replace(',', '.'))
            if lo <= number <= hi:
                return f'{number:g}' + (' ' + unit if unit else '')
    elif key in ('first_registration', 'portuguese_registration', 'approval_date', 'dav_deadline', 'production_date'):
        stamp = _date(value)
        if stamp and day(stamp.isoformat(), allow_future=key in ('approval_date', 'dav_deadline')):
            return stamp.isoformat()
    elif key in ('fuel', 'thermal_fuel'):
        from eu_market import FUEL_CODES, normalized
        return {'petrol': 'Gasolina', 'diesel': 'Gasóleo', 'electric': 'Elétrico',
                'hybrid': 'Híbrido', 'plug-in': 'Híbrido plug-in', 'lpg': 'GPL'}.get(FUEL_CODES.get(normalized(value)))
    elif key in ('first_country', 'previous_country'):
        if value.casefold() in ('us', 'eua', 'estados unidos', 'usa', 'united states'):
            return 'Estados Unidos'
        from fiscal_pt import IUC_COUNTRIES
        if value.upper() in IUC_COUNTRIES:
            return value.upper() if value.casefold() not in COUNTRY_NAMES else COUNTRY_NAMES[value.casefold()]
        name = unicodedata.normalize('NFKD', value.casefold()).encode('ascii', 'ignore').decode()
        return COUNTRY_NAMES.get(' '.join(name.split()))
    elif key in ('co2_cycle', 'weighted_consumption_cycle', 'vehicle_class'):
        return value.upper() if value.upper() in ({'WLTP', 'NEDC'} if key != 'vehicle_class' else {'M1'}) else None
    elif re.fullmatch(r'[\w */.-]{1,65}', value) and any(c.isalnum() for c in value):
        return ' '.join(value.split())
    return None


def matches_identity(text, kind, identifier):
    text = text[:300000]
    vins = {item.group(1).upper() for item in VIN_LABEL.finditer(text)}
    vins.update(re.findall(r'(?im)^\s*E[.) :]+([A-Z0-9]{17})\s*$', text.upper()))
    plates = {item.group(1) for item in PLATE_LABEL.finditer(text)}
    plates.update(re.findall(r'(?im)^\s*A[.) :]+([A-Z0-9]{2}[ -]?[A-Z0-9]{2}[ -]?[A-Z0-9]{2})\s*$', text))
    plates = {re.sub(r'[ -]', '', plate).upper() for plate in plates}
    if len(vins) > 1 or len(plates) > 1 or any(not VIN.fullmatch(vin) for vin in vins):
        return False
    if kind == 'VIN':
        matched = vins == {identifier}
    else:
        matched = kind == 'PLATE' and plates == {identifier.replace('-', '')}
    return matched


def extract(text, kind, identifier, *, include_conflicts=False):
    text = text[:300000]
    if not matches_identity(text, kind, identifier):
        return {}
    from portugal_history import kind as portuguese_document_kind

    registry = portuguese_document_kind([text]) == 'registry'
    seen = defaultdict(set)
    for line in text.splitlines():
        if len(line) > 125:
            continue
        for key, pattern in PATTERNS.items():
            if (key in REGISTRY_FIELDS) != registry:
                continue
            match = pattern.fullmatch(line)
            if match:
                seen[key].add(normalize(key, match.group(1)))
                break
    unique = {key: next(iter(values)) for key, values in seen.items() if len(values) == 1 and None not in values}
    if include_conflicts:
        unique.update({key: CONFLICT for key, values in seen.items() if len(values - {None}) > 1})
    return unique


def display(events):
    fields = defaultdict(set)
    for item in events:
        kind = str(item.get('event_type') or '')
        key = kind.removeprefix('Ficha documental: ')
        if kind.startswith('Ficha documental: ') and key in FIELDS:
            details = item.get('details') or ''
            value = CONFLICT if details == CONFLICT else normalize(key, details)
            if value:
                fields[key].add(value)
    rows = [(FIELDS[key][0], next(iter(values)) if len(values) == 1 else CONFLICT)
            for key, values in fields.items()]
    battery_sets = [fields.get(key, set()) for key in ('battery_gross', 'battery_usable')]
    if all(len(values) == 1 and CONFLICT not in values for values in battery_sets):
        gross, usable = (Decimal(next(iter(values)).split()[0]) for values in battery_sets)
        if usable > gross:
            labels = {FIELDS[key][0] for key in ('battery_gross', 'battery_usable')}
            rows = [(label, 'Capacidades incompatíveis · confirmar documentos') if label in labels else (label, value)
                    for label, value in rows]
    first = fields.get('first_registration', set())
    portuguese = fields.get('portuguese_registration', set())
    if len(first) == len(portuguese) == 1 and CONFLICT not in first | portuguese and next(iter(portuguese)) < next(iter(first)):
        rows = [(label, 'Datas incompatíveis · confirmar documentos')
                if label == FIELDS['portuguese_registration'][0] else (label, value)
                for label, value in rows]
    return rows


def import_budget(document_rows, declared_price=None, listings=(), *, calculated_isv=None, summary=None):
    """Summarize evidence without treating current asking prices as completed sales."""
    evidence = dict(document_rows)
    labels = [FIELDS[key][0] for key in BUDGET_FIELDS]
    if evidence.get(FIELDS['portuguese_registration'][0]) or not (
        (evidence.get(FIELDS['previous_country'][0]) in set(COUNTRIES) - {'Portugal'}
         or re.fullmatch('[A-Z]{2}', evidence.get(FIELDS['previous_country'][0], '')))
        or evidence.get(FIELDS['import_status'][0])
        or any(label in evidence for label in labels)
    ):
        return []

    def euros(amount):
        return f'{amount:,.2f}'.replace(',', ' ').replace('.', ',') + ' €'

    price = Decimal(declared_price) if type(declared_price) is int and declared_price > 0 else None
    price_label = 'Preço pedido declarado' if price is not None else 'Preço pedido'
    if price is None:
        from country_router import DOMAINS_BY_COUNTRY
        domains = {host for country, hosts in DOMAINS_BY_COUNTRY.items() if country != 'PT' for host in hosts}
        recent = []
        for item in listings:
            stamp = day(item.get('date'))
            amount = item.get('price_eur')
            host = urlsplit(item.get('url', '')).hostname or ''
            if (item.get('category') == 'Anúncio' and stamp and type(amount) is int and amount > 0
                    and 0 <= (date.today() - date.fromisoformat(stamp)).days <= 30
                    and host.removeprefix('www.') in domains):
                recent.append((stamp, amount))
        if recent:
            latest = max(stamp for stamp, _ in recent)
            prices = {amount for stamp, amount in recent if stamp == latest}
            if len(prices) == 1:
                price = Decimal(next(iter(prices)))
                price_label = f'Preço anunciado · {latest}'
            else:
                price_label = 'Preço pedido · anúncios divergentes'
    rows = [(price_label, euros(price) if price is not None else 'Por apurar')]
    values = [price]
    for key, label in zip(BUDGET_FIELDS, labels):
        if key == 'isv_quote' and calculated_isv is not None:
            values.append(calculated_isv)
            rows.append(('ISV calculado · AT', euros(calculated_isv)))
            continue
        original = evidence.get(label, '')
        normalized = normalize(key, original)
        amount = Decimal(normalized.removesuffix(' €')) if normalized else None
        values.append(amount)
        rows.append((label, euros(amount) if amount is not None else original or 'Por apurar'))

    known = [value for value in values if value is not None]
    if known:
        subtotal = sum(known)
        rows.append(('Total estimado' if len(known) == len(values) else 'Subtotal conhecido', euros(subtotal)))
    if summary is not None:
        summary.update(price=price, total=sum(known) if len(known) == len(values) else None)
    return rows
