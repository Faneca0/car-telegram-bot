"""Extract explicit technical fields from an identity-matched local document."""
import re
import unicodedata
from collections import defaultdict

from analyzer import PLATE_LABEL, VIN, VIN_LABEL, _date
from history_sources import day

# EU registration certificate codes or explicit labels found on CoCs.
FIELDS = {
    'first_registration': ('Primeira matrícula', r'B|primeira matrícula|first registration'),
    'portuguese_registration': ('Matrícula portuguesa desde', r'data da matrícula portuguesa|data da matrícula em Portugal|Portuguese registration date'),
    'previous_country': ('País de proveniência', r'país de proveniência|país da matrícula anterior|previous country of registration|pays de provenance|letztes Zulassungsland|país de procedencia|paese di provenienza|land van herkomst'),
    'variant_version': ('Tipo / variante / versão', r'D\.2|tipo / variante / versão'),
    'approval': ('Homologação', r'K|homologação europeia|EU type approval'),
    'displacement': ('Cilindrada', r'P\.1|cilindrada'),
    'power': ('Potência (kW)', r'P\.2|potência em kW'),
    'co2': ('CO₂ (ciclo não indicado)', r'V\.7'),
    'euro': ('Norma ambiental', r'V\.9|norma EURO'),
    'seats': ('Lotação', r'S\.1|lotação'),
    'range_wltp': ('Autonomia WLTP', r'autonomia WLTP|WLTP range'),
    'consumption': ('Consumo elétrico homologado', r'consumo elétrico homologado|certified electric consumption'),
    'co2_wltp': ('CO₂ WLTP', r'CO[₂2] WLTP'),
    'co2_nedc': ('CO₂ NEDC', r'CO[₂2] NEDC'),
}
PATTERNS = {key: re.compile(r'\s*(?:' + pattern + r')\s*[:=]\s*(.*?)\s*', re.I)
            for key, (_, pattern) in FIELDS.items()}
NUMERIC = {'displacement': (1, 30000, 'cm³'), 'power': (1, 2000, 'kW'),
           'co2': (0, 1000, 'g/km'), 'co2_wltp': (0, 1000, 'g/km'), 'co2_nedc': (0, 1000, 'g/km'),
           'seats': (1, 100, ''), 'range_wltp': (1, 2000, 'km'),
           'consumption': (1, 100, 'kWh/100 km')}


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
    if key in NUMERIC:
        lo, hi, unit = NUMERIC[key]
        match = re.fullmatch(r'(\d{1,5}(?:[.,]\d{1,2})?)(?:\s*' + re.escape(unit) + r')?' if unit
                             else r'(\d{1,3})', value, re.I)
        if match:
            number = float(match.group(1).replace(',', '.'))
            if lo <= number <= hi:
                return f'{number:g}' + (' ' + unit if unit else '')
    elif key in ('first_registration', 'portuguese_registration'):
        stamp = _date(value)
        if stamp and day(stamp.isoformat()):
            return stamp.isoformat()
    elif key == 'previous_country':
        name = unicodedata.normalize('NFKD', value.casefold()).encode('ascii', 'ignore').decode()
        return COUNTRY_NAMES.get(' '.join(name.split()))
    elif re.fullmatch(r'[\w */.-]{1,65}', value) and any(c.isalnum() for c in value):
        return ' '.join(value.split())
    return None


def extract(text, kind, identifier):
    text = text[:300000]
    vins = {item.group(1).upper() for item in VIN_LABEL.finditer(text)}
    vins.update(re.findall(r'(?im)^\s*E[.) :]+([A-Z0-9]{17})\s*$', text.upper()))
    plates = {item.group(1) for item in PLATE_LABEL.finditer(text)}
    plates.update(re.findall(r'(?im)^\s*A[.) :]+([A-Z0-9]{2}[ -]?[A-Z0-9]{2}[ -]?[A-Z0-9]{2})\s*$', text))
    plates = {re.sub(r'[ -]', '', plate).upper() for plate in plates}
    if len(vins) > 1 or len(plates) > 1 or any(not VIN.fullmatch(vin) for vin in vins):
        return {}
    if kind == 'VIN':
        matched = vins == {identifier}
    else:
        matched = kind == 'PLATE' and plates == {identifier.replace('-', '')}
    if not matched:
        return {}
    seen = defaultdict(set)
    for line in text.splitlines():
        if len(line) > 125:
            continue
        for key, pattern in PATTERNS.items():
            match = pattern.fullmatch(line)
            if match:
                seen[key].add(normalize(key, match.group(1)))
                break
    return {key: next(iter(values)) for key, values in seen.items() if len(values) == 1 and None not in values}


def display(events):
    fields = defaultdict(set)
    for item in events:
        kind = str(item.get('event_type') or '')
        key = kind.removeprefix('Ficha documental: ')
        if kind.startswith('Ficha documental: ') and key in FIELDS:
            value = normalize(key, item.get('details') or '')
            if value:
                fields[key].add(value)
    rows = [(FIELDS[key][0], next(iter(values)) if len(values) == 1 else 'Documentos associados divergem')
            for key, values in fields.items()]
    first = fields.get('first_registration', set())
    portuguese = fields.get('portuguese_registration', set())
    if len(first) == len(portuguese) == 1 and next(iter(portuguese)) < next(iter(first)):
        rows = [(label, 'Datas incompatíveis · confirmar documentos')
                if label == FIELDS['portuguese_registration'][0] else (label, value)
                for label, value in rows]
    return rows
