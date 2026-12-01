"""Read locally licensed, normalized ADEME/IDAE records by exact homologation."""
import json
import os
import stat
import sqlite3
from contextlib import closing
from functools import lru_cache

from eu_market import normalized, stamp

SOURCES = {
    'ADEME': 'https://www.data.gouv.fr/datasets/ademe-car-labelling',
    'IDAE': 'https://coches.idae.es/base-datos',
}
MAX_BYTES = 12_000_000


def identity(row):
    names = tuple(normalized(row.get(key)) for key in ('make', 'model'))
    codes = tuple(row.get(key) for key in ('approval', 'variant_version'))
    if not all(isinstance(code, str) and 0 < len(code) <= 65 for code in codes):
        return None
    values = (*names, *(' '.join(code.casefold().split()) for code in codes))
    return values if all(values) else None


@lru_cache(maxsize=4)
def load(path, details, source):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if os.fstat(stream.fileno()) != details:
            return {}
        raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or os.fstat(stream.fileno()) != details:
            return {}
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get('schema_version') != 1 or data.get('source') != source:
        return {}
    published = stamp(data.get('published_on'))
    entries = data.get('vehicles')
    licence = data.get('license')
    if not published or not isinstance(licence, str) or not 2 <= len(licence) <= 80 or not isinstance(entries, list):
        return {}
    index = {}
    for row in entries:
        if isinstance(row, dict) and (key := identity(row)):
            index.setdefault(key, []).append(row)
    return published, index


def matches(document, today):
    key = identity(document)
    if not key:
        return
    for source in SOURCES:
        path = os.getenv(f'CARBOT_{source}_CATALOGUE')
        if not path:
            continue
        try:
            details = os.stat(path)
            if not stat.S_ISREG(details.st_mode) or details.st_size > MAX_BYTES:
                continue
            loaded = load(path, details, source)
        except (OSError, ValueError, RecursionError):
            continue
        if loaded and loaded[0] <= today:
            published, index = loaded
            for row in index.get(key, ()):
                yield source, published, row


def specification(document, today):
    codes = {}
    for source, published, row in matches(document, today):
        value = row.get('engine_code')
        code = normalized(value)
        if code:
            codes.setdefault(code, []).append((str(value), source, published))
    if not codes:
        return [], set(), False
    explicit = normalized(document.get('engine_code'))
    sources = {source for rows in codes.values() for _, source, _ in rows}
    if len(codes) > 1 or (explicit and explicit not in codes):
        return [('Código divergente no catálogo por homologação', 'Confirma os dados no CoC ou fabricante.')], sources, True
    entries = next(iter(codes.values()))
    if explicit:
        label = 'Código corroborado por homologação'
    else:
        label = 'Código possível por homologação'
    details = ' / '.join(sorted({f'{value} · {source} · {published}' for value, source, published in entries}))
    return [(label, details)], sources, False



def historical_fuel_consumption(document, number):
    from eu_market import FUEL_CODES
    import mechanical_catalogue

    fuel = FUEL_CODES.get(normalized(document.get('thermal_fuel') or document.get('fuel')))
    energy = {'diesel': 'GO', 'petrol': 'ES'}.get(fuel)
    if energy is None or not document.get('variant_version'):
        return None
    try:
        with closing(mechanical_catalogue.connect()) as index:
            rows = mechanical_catalogue.archive_matches(index, mechanical_catalogue.brand(document.get('make')),
                                                        normalized(document.get('model')), document['variant_version'])
    except (OSError, sqlite3.Error):
        return None
    values = {number(row['consumption'], 0.1, 100) for row in rows}
    if len(values) == 1 and None not in values and all(row['energy_code'] == energy for row in rows):
        return next(iter(values)), None, 'ADEME 2015 · cenário por código TVV documental'
    return None


def consumption(document, today, number):
    candidates = {}
    for source, published, row in matches(document, today):
        if row.get('cycle') not in ('NEDC', 'WLTP'):
            continue
        for field in ('fuel_consumption', 'consumption'):
            value = number(row.get(field), 0.1, 100)
            if value is not None:
                candidates.setdefault(field, []).append((value, row['cycle'], f'{source} · {published}'))
    result = {}
    for field, entries in candidates.items():
        if len({(value, cycle) for value, cycle, _ in entries}) == 1:
            value, cycle, _ = entries[0]
            result[field] = value, cycle, ' / '.join(sorted({source for _, _, source in entries}))
    if 'fuel_consumption' not in candidates:
        historical = historical_fuel_consumption(document, number)
        if historical:
            result['fuel_consumption'] = historical
    return result
