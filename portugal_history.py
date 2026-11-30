"""Conservative readers for Portuguese inspection and insurance documents."""
import re
import unicodedata
from datetime import date

IMT = 'https://www.imt-ip.pt/veiculos/certidoes-de-veiculos/'
ASF = 'https://www.asf.com.pt/pt/web/site-fga/verificar-matr%C3%ADcula'
DUA = 'https://justica.gov.pt/Registos/Veiculos/Documentos-do-veiculo'
SOURCE = 'Inspeções PT · documento associado'
CLAIM = 'Sinistro · documento associado'
MILEAGE = r'(\d{1,3}(?:[ .\u00a0\u202f]\d{3}){1,2}|\d{1,7})'
STAMP = r'(\d{4}-\d{2}-\d{2}|\d{2}[/-]\d{2}[/-]\d{4})'


def normalized(text):
    return ''.join(ch for ch in unicodedata.normalize('NFD', text.casefold())
                   if not unicodedata.combining(ch))


def kind(pages):
    for page in pages:
        heading = normalized(' '.join(page.splitlines()[:12]))
        if re.search(r'\b(?:relatorio|certidao|ficha) (?:d[aeo]s? )?(?:resultados (?:d[aeo]s? )?)?inspec(?:ao|oes)\b', heading):
            return 'inspection'
        if re.search(r'\b(?:declaracao (?:de )?(?:historial de )?sinistros|relatorio de peritagem)\b', heading):
            return 'insurance'
    return None


def identity(text):
    from analyzer import PLATE_LABEL, VIN_LABEL, VIN
    plates = {re.sub('[ -]', '', item.group(1)).upper() for item in PLATE_LABEL.finditer(text)}
    vins = {item.group(1).upper() for item in VIN_LABEL.finditer(text)}
    plates.update(re.sub('[ -]', '', value).upper() for value in
                  re.findall(r'(?im)^\s*A[.) :]+([A-Z0-9]{2}[ -]?[A-Z0-9]{2}[ -]?[A-Z0-9]{2})\s*$', text))
    vins.update(re.findall(r'(?im)^\s*E[.) :]+([A-Z0-9]{17})\s*$', text.upper()))
    if len(plates) > 1 or len(vins) > 1 or any(not VIN.fullmatch(vin) for vin in vins):
        return None
    return {'plate': next(iter(plates), None), 'vin': next(iter(vins), None)}


def readings(pages, digest, methods, doc_kind):
    from analyzer import _date, _mileage
    if doc_kind != 'inspection':
        return []
    vehicle = identity('\n'.join(pages))
    if not vehicle or not any(vehicle.values()):
        return []
    rows = []
    for page_number, (page, method) in enumerate(zip(pages, methods), 1):
        in_table = False
        lines = normalized(page).splitlines()
        observations = []
        for line in lines:
            match = re.fullmatch(r'\s*' + STAMP + r'[ |;\t]+' + MILEAGE + r'\s*(?:km)?\s*', line)
            if re.search(r'\bdata\b.{0,48}\b(?:quilometragem|odometro|km)\b', line):
                in_table = True
                continue
            if not match:
                in_table = False
                continue
            if in_table:
                observations.append(match.groups())
        if not observations:
            dates = {match[1] for line in lines if (match := re.fullmatch(
                r'\s*data da inspecao\s*[:=]\s*' + STAMP + r'\s*', line))}
            distances = {match[1] for line in lines if (match := re.fullmatch(
                r'\s*(?:odometro|quilometragem)\s*[:=]\s*' + MILEAGE + r'\s*(?:km)?\s*', line))}
            if len(dates) == len(distances) == 1:
                observations.append((dates.pop(), distances.pop()))
        for raw_date, raw_km in observations:
            stamp = _date(raw_date)
            km = _mileage(re.sub(r'\s', '', raw_km), 'km')
            if stamp and date(1900, 1, 1) <= stamp <= date.today() and km is not None:
                rows.append(dict(vehicle, date=stamp.isoformat(), mileage=km, mileage_kind='odometer',
                                 unit='km', source=SOURCE, source_hash=digest, type='Inspeção periódica',
                                 page=page_number, method=method, verified=False))
    return rows


def claim_dates(text):
    from analyzer import _date
    dates = set()
    for line in normalized(text).splitlines():
        match = re.fullmatch(r'\s*data d[oe] (?:sinistro|acidente)\s*[:=]\s*' + STAMP + r'\s*', line)
        if match and (stamp := _date(match[1])) and date(1900, 1, 1) <= stamp <= date.today():
            dates.add(stamp.isoformat())
    return sorted(dates)
