"""Read locally licensed, normalized ADEME/IDAE records by exact homologation."""
import json
import os
import stat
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


def consumption(document, today, number):
    key = identity(document)
    if not key:
        return {}
    candidates = {}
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
        if not loaded or loaded[0] > today:
            continue
        published, index = loaded
        for row in index.get(key, ()):
            if row.get('cycle') not in ('NEDC', 'WLTP'):
                continue
            for field in ('fuel_consumption', 'consumption'):
                value = number(row.get(field), 0.1, 100)
                if value is not None:
                    candidates.setdefault(field, []).append((value, row['cycle'], f'{source} · {published}'))
    result = {}
    for field, matches in candidates.items():
        if len({(value, cycle) for value, cycle, _ in matches}) == 1:
            value, cycle, _ = matches[0]
            result[field] = value, cycle, ' / '.join(sorted({source for _, _, source in matches}))
    return result
