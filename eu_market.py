"""Local, licensed advertised-price comparisons for selected European markets."""
import json
import os
import re
import stat
import unicodedata
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from statistics import median, quantiles

COUNTRIES = {
    'PT': 'Portugal', 'FR': 'França', 'DE': 'Alemanha', 'BE': 'Bélgica',
    'ES': 'Espanha', 'NL': 'Países Baixos', 'IT': 'Itália',
}
LICENSES = frozenset({'CC0-1.0', 'CC-BY-4.0', 'CC-BY-SA-4.0', 'ODbL-1.0'})
FUELS = {
    'petrol': ('petrol', 'gasoline', 'gasolina', 'essence', 'benzin', 'benzina', 'benzine'),
    'diesel': ('diesel', 'gasoleo', 'gazole', 'gasoil'),
    'electric': ('electric', 'eletrico', 'electrique', 'elektrisch', 'elettrico', 'bev'),
    'hybrid': ('hybrid', 'hybride', 'hibrido', 'hybrid benzin', 'hybrid petrol', 'hev'),
    'plug-in': ('plug in', 'plug in hybrid', 'plug in hybride', 'hibrido plug in', 'phev'),
    'lpg': ('lpg', 'gpl', 'glp', 'autogas'),
}
FUEL_CODES = {name: code for code, aliases in FUELS.items() for name in aliases}
MAX_BYTES = 4_000_000
MAX_ROWS = 20_000
MAX_AGE_DAYS = 90
MIN_COMPARABLES = 5
ID = re.compile(r'[A-Za-z0-9_.:/-]{1,100}', re.ASCII)


def normalized(value):
    if not isinstance(value, str) or len(value) > 100:
        return ''
    text = unicodedata.normalize('NFKD', value.casefold()).encode('ascii', 'ignore').decode()
    words = ' '.join(re.findall('[a-z0-9]+', text))
    return '' if words in {'n d', 'n a', 'unknown', 'none', 'desconhecido', 'nao disponivel'} else words


def integer(value, low, high):
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,8}', value):
        value = int(value)
    return value if type(value) is int and low <= value <= high else None


def stamp(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def signature(fields, current_year):
    if not isinstance(fields, dict):
        return None
    make, model = (normalized(fields.get(key)) for key in ('make', 'model'))
    year = integer(fields.get('year'), 1950, current_year + 1)
    km = integer(fields.get('km'), 0, 1_000_000)
    fuel = FUEL_CODES.get(normalized(fields.get('fuel')))
    if not make or not model or year is None or km is None or not fuel:
        return None
    return (
        make, model, year, km, fuel, normalized(fields.get('engine_code')),
        integer(fields.get('engine_size'), 1, 20000), normalized(fields.get('version')),
    )


def _file_version(details):
    return details.st_dev, details.st_ino, details.st_size, details.st_mtime_ns, details.st_ctime_ns


@lru_cache(maxsize=2)
def _load(path, version, today):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as handle:
        details = os.fstat(handle.fileno())
        if not stat.S_ISREG(details.st_mode) or _file_version(details) != version:
            raise ValueError('Catálogo alterado durante a leitura.')
        data = handle.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or _file_version(os.fstat(handle.fileno())) != version:
            raise ValueError('Catálogo excede o limite ou foi alterado durante a leitura.')
    catalogue = json.loads(data)
    if not isinstance(catalogue, dict) or type(catalogue.get('schema_version')) is not int or catalogue['schema_version'] != 1:
        raise ValueError('Versão de catálogo desconhecida.')
    source, license_id = catalogue.get('source'), catalogue.get('license')
    if (not isinstance(source, str) or not re.fullmatch(r'[\w .()/-]{2,64}', source)
            or not source.strip() or not isinstance(license_id, str) or license_id not in LICENSES):
        raise ValueError('Origem ou licença ausente.')
    published = stamp(catalogue.get('published_on'))
    listings = catalogue.get('listings')
    if not published or published > today or not isinstance(listings, list) or len(listings) > MAX_ROWS:
        raise ValueError('Data ou registos de catálogo inválidos.')
    index = defaultdict(list)
    since = today - timedelta(days=MAX_AGE_DAYS)
    if published >= since:
        for sample in _listings(listings, since, published, today.year):
            _, _, candidate = sample
            index[candidate[0], candidate[1], candidate[4]].append(sample)
    return source.strip(), license_id, published, index


def _matches(query, candidate):
    make, model, year, km, fuel, engine, size, version = query
    c_make, c_model, c_year, c_km, c_fuel, c_engine, c_size, c_version = candidate
    km_window = max(15_000, min(50_000, km * 0.25))
    return (
        (make, model, fuel) == (c_make, c_model, c_fuel)
        and abs(year - c_year) <= 1 and abs(km - c_km) <= km_window
        and (not engine or engine == c_engine)
        and (size is None or c_size is not None and abs(size - c_size) <= 50)
        and (not version or version == c_version)
    )


def _listings(listings, since, published, year):
    """Deduplicate a source's listing and prefer its latest explicit observation."""
    latest = {}
    for listing in listings:
        if not isinstance(listing, dict) or listing.get('kind') != 'asking_price':
            continue
        source_id, advert_id = listing.get('source_id'), listing.get('advert_id')
        if not all(isinstance(key, str) and ID.fullmatch(key) for key in (source_id, advert_id)):
            continue
        observed = stamp(listing.get('observed_on'))
        if not observed or not since <= observed <= published:
            continue
        country = listing.get('country')
        price = integer(listing.get('price_eur'), 1, 10_000_000)
        details = signature(listing, year)
        shared_id = listing.get('canonical_advert_id')
        shared_id = shared_id if isinstance(shared_id, str) and ID.fullmatch(shared_id) else None
        sample = (country, price, details, shared_id) if isinstance(country, str) and country in COUNTRIES and price and details else None
        key = source_id.casefold(), advert_id
        previous = latest.get(key)
        if previous is None or observed > previous[0]:
            latest[key] = observed, sample
        elif observed == previous[0] and sample != previous[1]:
            latest[key] = observed, None
    # Cross-site duplicates require a shared ID explicitly supplied by the catalogue.
    deduplicated = []
    shared = {}
    for observed, sample in latest.values():
        if sample is None:
            continue
        country, price, details, shared_id = sample
        if shared_id is None:
            deduplicated.append((country, price, details))
            continue
        key = country, shared_id
        entry = country, price, details
        previous = shared.get(key)
        if previous is None or observed > previous[0]:
            shared[key] = observed, entry
        elif observed == previous[0] and entry != previous[1]:
            shared[key] = observed, None
    return deduplicated + [sample for _, sample in shared.values() if sample is not None]


def _euros(value):
    places = 0 if value == int(value) else 2
    return f'{value:,.{places}f}'.replace(',', ' ').replace('.', ',') + ' €'


def compare(vehicle, *, path=None, today=None, asking_price=None):
    """Return display-ready rows without storing identifiers or making requests."""
    path = path if path is not None else os.getenv('CARBOT_MARKET_CATALOGUE')
    if not path:
        return {'status': 'disabled', 'rows': [], 'note': ''}
    today = today or date.today()
    query = signature(vehicle, today.year)
    if query is None:
        return {'status': 'insufficient_vehicle_data', 'rows': [],
                'note': 'São necessários marca, modelo, ano, combustível e quilometragem.'}
    since = today - timedelta(days=MAX_AGE_DAYS)
    try:
        path = Path(path).absolute()
        details = path.stat()
        if not stat.S_ISREG(details.st_mode) or details.st_size > MAX_BYTES:
            raise ValueError('Catálogo inválido.')
        source, license_id, published, index = _load(path, _file_version(details), today)
    except (OSError, ValueError, RecursionError):
        return {'status': 'unavailable', 'rows': [], 'note': ''}
    if published < since:
        return {'status': 'stale', 'rows': [], 'note': ''}
    by_country = defaultdict(list)
    for country, price, candidate in index.get((query[0], query[1], query[4]), ()):
        if _matches(query, candidate):
            by_country[country].append(price)
    rows = []
    for code, country in COUNTRIES.items():
        values = by_country.get(code, [])
        if len(values) >= MIN_COMPARABLES:
            q1, middle, q3 = quantiles(values, n=4, method='inclusive')
            rows.append((country, f'Mín. {_euros(min(values))} · Q1 {_euros(q1)} · Mediana {_euros(middle)} · Q3 {_euros(q3)} · '
                                  f'Máx. {_euros(max(values))} · {len(values)} anúncios distintos na fonte'))
    pt_prices = by_country.get('PT', [])
    asking_price = integer(asking_price, 1, 10_000_000)
    if len(pt_prices) >= MIN_COMPARABLES and asking_price is not None:
        q1, middle, q3 = quantiles(pt_prices, n=4, method='inclusive')
        position = 'abaixo do quartil inferior' if asking_price < q1 else (
            'acima do quartil superior' if asking_price > q3 else 'dentro dos 50% centrais da amostra'
        )
        difference = asking_price - middle
        relative = f'{difference / middle:+.1%}'.replace('.', ',') if difference else '0,0%'
        rows.append(('Preço pedido · Portugal',
                     f'{_euros(asking_price)} · {position} · {relative} face à mediana'))
    note = (f'{source} · {license_id} · Catálogo de {published.strftime("%d/%m/%Y")}. '
            f'Preços pedidos dos últimos {MAX_AGE_DAYS} dias, com pelo menos {MIN_COMPARABLES} anúncios por país. '
            'Ano ±1, janela de quilometragem de 15 a 50 mil km e combustível igual. '
            'Custos de importação e estado do veículo excluídos.')
    return {'status': 'ok' if rows else 'insufficient_comparables', 'rows': rows, 'note': note,
            'pt_median': median(by_country['PT']) if len(by_country['PT']) >= MIN_COMPARABLES else None}
