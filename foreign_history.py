"""Conservative extraction of explicit mileage rows in HistoVec and Car-Pass."""
import re
from datetime import date

TITLE = re.compile(r'^\s*(histovec|car[ -]pass)(?:\s|$)', re.I)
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
    from analyzer import VIN, _date, _mileage

    titles = {match.group(1).casefold().replace(' ', '-') for page in pages
              for line in page.splitlines()[:12] if (match := TITLE.match(line))}
    if not titles:
        return None
    if len(titles) != 1:
        return []
    vins = {vin.upper() for page in pages for vin in VIN_LABEL.findall(page)}
    from analyzer import VIN_LABEL as standard_vin_label
    vins.update(vin.upper() for page in pages for vin in standard_vin_label.findall(page))
    if len(vins) != 1:
        return []
    vin = next(iter(vins))
    if not VIN.fullmatch(vin):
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
