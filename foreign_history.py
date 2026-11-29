"""Conservative extraction of explicit mileage in foreign history and inspection reports."""
import re
from datetime import date

TITLE = re.compile(r'^\s*(histovec|car[ -]pass)(?:\s|$)', re.I)
INSPECTOR = re.compile(r'^\s*(t[üu]v|dekra)(?:\s|[–-]|$)', re.I)
INSPECTION_REPORT = re.compile(r'\b(?:untersuchungsbericht|hauptuntersuchung|prüfbericht)\b', re.I)
INSPECTION_DATE = re.compile(
    r'^\s*(?:prüfdatum|untersuchungsdatum|datum der hauptuntersuchung)\s*[:=]\s*'
    r'(\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})\s*$', re.I,
)
INSPECTION_MILEAGE = re.compile(
    r'^\s*(?:kilometerstand|kilometerstand bei der untersuchung|tachostand)\s*[:=]\s*'
    r'(\d{1,3}(?:[ .  ]\d{3}){1,2}|\d{1,7})\s*km\s*$', re.I,
)
DOCUMENT_SOURCES = frozenset(('HistoVec', 'Car-Pass', 'TÜV', 'DEKRA'))

HEADER = re.compile(
    r'\b(?:historique des kilométrages|kilometertellerstanden|historiek van de kilometerstand)\b'
    r'|\b(?:date|datum)\b[^\n]{0,36}\b(?:kilom[ée]trage|kilometerstand)\b',
    re.I,
)
VIN_LABEL = re.compile(
    r'(?im)^\s*(?:VIN|num[ée]ro VIN|num[ée]ro de ch[âa]ssis|chassisnummer|fahrgestellnummer)'
    r'\s*[:=]?\s*([A-Z0-9]{17})\s*$'
)
READING = re.compile(
    r'^\s*(\d{2}[/-]\d{2}[/-]\d{4}|\d{4}-\d{2}-\d{2})'
    r'[ \t|;]+(\d{1,3}(?:[ .\u00a0\u202f]\d{3}){1,2}|\d{1,7})\s*km\s*$',
    re.I,
)
OTHER_SECTION = re.compile(r'^\s*(?:historique|historiek|statut|gegevens|identification|opmerkingen)\b', re.I)


def readings(pages, digest, methods):
    """Return None for other PDFs, or candidate readings for a recognized report."""
    from analyzer import _date, _mileage

    titles = {match.group(1).casefold().replace(' ', '-') for page in pages
              for line in page.splitlines()[:12] if (match := TITLE.match(line))}
    inspectors = {'DEKRA' if match.group(1).casefold() == 'dekra' else 'TÜV'
                  for page in pages if INSPECTION_REPORT.search(page)
                  for line in page.splitlines()[:12] if (match := INSPECTOR.match(line))}
    if not titles and not inspectors:
        return None
    if inspectors:
        return [] if titles or len(inspectors) != 1 else inspection_readings(pages, digest, methods, inspectors.pop())

    if len(titles) != 1:
        return []
    vin = document_vin(pages)
    if not vin:
        return []
    source = 'HistoVec' if 'histovec' in titles else 'Car-Pass'
    seen = set()
    result = []
    for number, (page, method) in enumerate(zip(pages, methods), 1):
        in_table = False
        for line in page.splitlines():
            if HEADER.search(line):
                in_table = True
                continue
            if OTHER_SECTION.search(line):
                in_table = False
            match = READING.fullmatch(line) if in_table else None
            if not match:
                continue
            stamp = _date(match.group(1))
            km = _mileage(match.group(2).replace('\u202f', ' '), 'km')
            if not stamp or not date(1900, 1, 1) <= stamp <= date.today() or km is None:
                continue
            key = (stamp, km)
            if key not in seen:
                seen.add(key)
                result.append({
                    'date': stamp.isoformat(), 'mileage': km, 'mileage_kind': 'odometer',
                    'unit': 'km', 'vin': vin, 'source': source, 'source_hash': digest,
                    'page': number, 'method': method, 'verified': False,
                })
    return result


def document_vin(pages):
    from analyzer import VIN, VIN_LABEL as standard_vin_label

    vins = {vin.upper() for page in pages for vin in VIN_LABEL.findall(page)}
    vins.update(vin.upper() for page in pages for vin in standard_vin_label.findall(page))
    if len(vins) == 1:
        vin = next(iter(vins))
        if VIN.fullmatch(vin):
            return vin
    return None


def inspection_readings(pages, digest, methods, source):
    from analyzer import _date, _mileage

    vin = document_vin(pages)
    if not vin:
        return []
    result = []
    seen = set()
    for number, (page, method) in enumerate(zip(pages, methods), 1):
        if not INSPECTION_REPORT.search(page):
            continue
        lines = page.splitlines()
        dates = {_date(match.group(1).replace('.', '/')) for line in lines
                 if (match := INSPECTION_DATE.fullmatch(line))}
        mileage = {_mileage(match.group(1).replace(' ', ' '), 'km') for line in lines
                   if (match := INSPECTION_MILEAGE.fullmatch(line))}
        if len(dates) != 1 or len(mileage) != 1:
            continue
        stamp, km = next(iter(dates)), next(iter(mileage))
        if not stamp or not date(1900, 1, 1) <= stamp <= date.today() or km is None or (stamp, km) in seen:
            continue
        seen.add((stamp, km))
        result.append({
            'date': stamp.isoformat(), 'mileage': km, 'mileage_kind': 'odometer',
            'unit': 'km', 'vin': vin, 'source': source, 'source_hash': digest,
            'page': number, 'method': method, 'verified': False, 'type': 'Inspeção · leitura documental',
        })
    return result
