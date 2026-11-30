"""Reconcile dated documentary readings with independently collected listings."""
from bisect import bisect_left
from collections import defaultdict
from datetime import date
from urllib.parse import urlsplit

from listing_history import SITES
from portugal_history import SOURCE as PT_INSPECTION_SOURCE
from vin_international import DOMAINS


NAMED_SOURCES = frozenset({'HistoVec', 'Car-Pass', 'TÜV', 'DEKRA', 'DVSA MOT'})
DOCUMENT_SOURCES = {name.casefold(): name for name in NAMED_SOURCES | {PT_INSPECTION_SOURCE}}
LISTING_SOURCES = {host: source for host, (source, _) in SITES.items()}
LISTING_DOMAINS = tuple(domain for domain, kind in DOMAINS.items() if kind == 'Anúncio')


def _reading(stamp, km, today):
    if not isinstance(stamp, str) or type(km) is not int or not 0 <= km <= 10_000_000:
        return None
    try:
        day = date.fromisoformat(stamp)
    except ValueError:
        return None
    return (day, km) if date(1900, 1, 1) <= day <= today else None


def _documentary_readings(analysis, history, today):
    # The old timeline keeps only its strongest representative per date.
    observations = analysis.get('odometer_evidence')
    if observations is None:
        observations = list(analysis.get('timeline', ()))
        for alert in analysis.get('alerts', ()):
            if alert.get('code') == 'SAME_DAY_CONFLICT':
                observations.extend(alert.get('evidence', ()))

    by_reading = defaultdict(set)
    by_digest = defaultdict(set)
    for observation in observations:
        reading = _reading(observation.get('date'), observation.get('mileage'), today)
        if not reading or observation.get('identity_matched') is not True:
            continue
        method = observation.get('method')
        source = DOCUMENT_SOURCES.get(str(observation.get('source', '')).strip().casefold())
        if method == 'API DVSA' and observation.get('verified') is True:
            source = 'DVSA MOT'
        elif method in ('pdf_text', 'ocr'):
            source = source if source and source != 'DVSA MOT' else 'Documento associado'
        else:
            continue
        digest = observation.get('source_hash')
        if isinstance(digest, str) and digest:
            by_digest[(*reading, digest)].add(source)
        else:
            by_reading[reading].add(source)

    for (day, km, _), sources in by_digest.items():
        # Renamed copies share a digest and cannot corroborate themselves.
        by_reading[(day, km)].add(next(iter(sources)) if len(sources) == 1 else 'Documento associado')

    mot = history.get('mot') or {}
    if mot.get('status') == 'ok' and (mot.get('vin_echo') is True or mot.get('lookup_kind') == 'registration'):
        for test in mot.get('tests', ()):
            reading = _reading(test.get('date'), test.get('km'), today)
            if reading:
                by_reading[reading].add('DVSA MOT')

    by_day = defaultdict(dict)
    for (day, km), sources in by_reading.items():
        by_day[day][km] = sources
    return by_day


def _advertised_readings(history, photos, today):
    readings = defaultdict(set)
    if photos.get('status') in ('ok', 'partial'):
        for item in photos.get('listings', ()):
            reading = _reading(item.get('date'), item.get('km'), today)
            source = item.get('source')
            if reading and source in LISTING_SOURCES.values():
                readings[reading].add(source)

    search = history.get('vin_web') or {}
    if search.get('status') in ('ok', 'partial'):
        for item in search.get('records', ()):
            reading = _reading(item.get('date'), item.get('km'), today)
            if not reading or item.get('category') != 'Anúncio':
                continue
            try:
                url = urlsplit(item.get('url', ''))
                host = url.hostname or ''
                if url.scheme != 'https' or url.username or url.password or url.port not in (None, 443):
                    continue
            except (ValueError, TypeError, AttributeError):
                continue
            domain = next((domain for domain in LISTING_DOMAINS
                           if host == domain or host.endswith('.' + domain)), None)
            if domain:
                readings[reading].add(LISTING_SOURCES.get(domain, domain))
    # Equal claims on different portals may be mirrors of one listing.
    return readings


def _detail(day, km, sources):
    return f"{day:%d/%m/%Y} · {km:,}".replace(',', ' ') + ' km · ' + ', '.join(sorted(sources))


def reconcile(analysis, history, photos, *, today=None, include_latest=False):
    """Return compact evidence rows for the dossier, without assigning a risk score."""
    if _identity_conflict(analysis, history):
        return []
    today = today or date.today()
    documents = _documentary_readings(analysis, history, today)
    advertised = _advertised_readings(history, photos, today)
    latest = []
    if include_latest:
        if documents:
            stamp = max(documents)
            latest.append(_latest_row(stamp, documents[stamp],
                                      'Última leitura documental', 'Última data documental com divergência'))
        if advertised:
            stamp = max(day for day, _ in advertised)
            readings = {km: sources for (day, km), sources in advertised.items() if day == stamp}
            if documents or len(readings) > 1:
                latest.append(_latest_row(stamp, readings, 'Último valor anunciado',
                                          'Última data de anúncios com divergência'))
    document_days = sorted(documents)
    conflicts = []
    matches = []
    for day in reversed(document_days):
        readings = documents[day]
        sources = set().union(*readings.values())
        if len(readings) > 1 and (not include_latest or day != document_days[-1]):
            conflicts.append(('Divergência documental', _readings_detail(day, readings)))
        elif len(readings) == 1 and len(sources & NAMED_SOURCES) >= 2:
            matches.append(('Coincidência documental', _detail(day, next(iter(readings)), sources)))

    indicative = []
    for (stamp, km), sources in sorted(advertised.items(), reverse=True):
        index = bisect_left(document_days, stamp)
        same_day = index < len(document_days) and document_days[index] == stamp
        # Take the closest earlier reading or a same-day reading. A disputed
        # documentary date cannot serve as a baseline for an advertisement.
        if not same_day and index == 0:
            continue
        prior = document_days[index if same_day else index - 1]
        if len(documents[prior]) != 1:
            continue
        doc_km, doc_sources = next(iter(documents[prior].items()))
        significant_drop = doc_km - km >= max(1000, round(doc_km / 100))
        if (same_day and km != doc_km) or (not same_day and significant_drop):
            label = 'Anúncio difere no mesmo dia' if same_day else 'Anúncio posterior indica menos km'
            indicative.append((label, 'Documento: ' + _detail(prior, doc_km, doc_sources)
                               + ' / Publicação: ' + _detail(stamp, km, sources)))

    return (latest + conflicts + indicative + matches)[:6]


def _latest_row(day, readings, single_label, conflict_label):
    label = single_label if len(readings) == 1 else conflict_label
    return label, _readings_detail(day, readings)


def _readings_detail(day, readings):
    ordered = sorted(readings.items())
    visible = ordered if len(ordered) <= 4 else ordered[:2] + ordered[-2:]
    details = [_detail(day, km, sources) for km, sources in visible]
    if len(visible) < len(ordered):
        details.append(f'{len(ordered) - len(visible)} valores adicionais')
    return ' / '.join(details)



def _identity_conflict(analysis, history):
    return history.get('identity_conflict') or any(
        alert.get('code') == 'IDENTITY_CONFLICT' for alert in analysis.get('alerts', ())
    )


def usage(analysis, history, *, today=None):
    if _identity_conflict(analysis, history):
        return []
    documents = _documentary_readings(analysis, history, today or date.today())
    points = [(stamp, next(iter(readings))) for stamp, readings in sorted(documents.items())
              if len(readings) == 1]
    if not points:
        return []
    peak_date, peak = max(points, key=lambda point: (point[1], point[0]))
    rows = [('Maior leitura documental sem divergência na data',
             _detail(peak_date, peak, documents[peak_date][peak]))]
    for stamp, readings in sorted(documents.items(), reverse=True):
        if len(readings) != 2:
            continue
        low, high = sorted(readings)
        if low >= 1000 and abs(high - low * 1.609344) <= high * 0.005:
            rows.append(('Possível divergência de unidade',
                         f'{stamp:%d/%m/%Y} · a relação aproxima-se da conversão milhas/km. Confirma as unidades nos originais.'))
            break
    stamps = sorted(documents)
    if len(stamps) > 1:
        gap_start, gap_end = max(zip(stamps, stamps[1:]), key=lambda pair: pair[1] - pair[0])
        gap_days = (gap_end - gap_start).days
        if gap_days >= 365:
            rows.append(('Maior intervalo sem leitura documental intermédia',
                         f'{gap_start:%d/%m/%Y} a {gap_end:%d/%m/%Y} · {gap_days} dias'))
    if len(points) < 2:
        return rows
    start, first = points[-2]
    end, last = points[-1]
    if any(start < stamp <= end and len(readings) > 1 for stamp, readings in documents.items()):
        return rows
    elapsed = (end - start).days
    delta = last - first
    window = f'{start:%d/%m/%Y} a {end:%d/%m/%Y} · {elapsed} dias'
    if delta < 0:
        rows.append(('Descida entre leituras documentais',
                     f'{abs(delta):,} km · {window}'.replace(',', ' ')))
    else:
        rows.append(('Distância entre as últimas leituras comparáveis',
                     f'{delta:,} km · {window}'.replace(',', ' ')))
        if elapsed >= 180:
            rows.append(('Média anualizada no intervalo',
                         f'{round(delta * 365.2425 / elapsed):,} km/ano · {window}'.replace(',', ' ')))
    return rows
