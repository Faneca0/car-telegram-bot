"""Compare independently observed public records without retaining pages or photos."""
from collections import defaultdict
from datetime import date
import hashlib
import json
from urllib.parse import urlsplit

import database
from history_sources import day
import listing_history
import vin_international


def snapshot(photos, history):
    feeds = {}
    for name, result, field in (
        ('Anúncios por matrícula', photos, 'listings'),
        ('Registos por VIN', history.get('vin_web') or {}, 'records'),
    ):
        if result.get('status') != 'ok':
            continue
        rows = []
        observed_on = day(result.get('consulted'))
        for item in (result.get(field) or ())[:20]:
            urls = [url for _, url in item.get('sources', ()) if listing_history.site(url)]
            if name == 'Registos por VIN' and vin_international.category(item.get('url')):
                urls = [item['url']]
            if not urls:
                continue
            aliases = sorted({hashlib.sha256((parsed.hostname.removeprefix('www.') + parsed.path.rstrip('/')).encode()).hexdigest()
                              for url in urls if (parsed := urlsplit(url)).hostname})
            rows.append({'ids': aliases, 'price': item.get('price_eur', item.get('price')),
                         'km': item.get('km'), 'date': item.get('date'),
                         'source': item.get('source') or item.get('category') or name,
                         'observed_on': observed_on, 'first_seen': observed_on,
                         'advert': name == 'Anúncios por matrícula' or item.get('category') == 'Anúncio'})
        feeds[name] = rows
    if photos.get('status') == 'ok':
        feeds['Fotografias'] = sorted({hashlib.sha256(item['data']).hexdigest()
                                      for item in (photos.get('photos') or ())
                                      if isinstance(item.get('data'), bytes)})[:10]
    return feeds


def comparison(previous, current):
    rows = []
    for name, records in current.items():
        if name not in previous:
            continue
        if name == 'Fotografias':
            count = len(set(records) - set(previous[name]))
            if count:
                rows.append(('Fotografias públicas novas', str(count)))
            continue
        old = defaultdict(list)
        for record in previous[name]:
            for alias in record['ids']:
                old[alias].append(record)
        seen = set()
        for record in records:
            candidates = [item for alias in record['ids'] for item in old[alias]]
            current_values = tuple(record[field] for field in ('date', 'km', 'price'))
            detail = ' · '.join(filter(None, (record['source'], record['date'])))
            if not candidates:
                if any(tuple(item[field] for field in ('date','km','price')) == current_values
                       for item in previous[name]) and any(value is not None for value in current_values[1:]):
                    continue
                described = [detail]
                for field, unit in (('km', 'km'), ('price', '€')):
                    if type(record[field]) is int:
                        described.append(f'{record[field]:,}'.replace(',', ' ') + f' {unit}')
                finding = ('Novo registo público', ' · '.join(described))
                if finding not in seen:
                    rows.append(finding)
                    seen.add(finding)
                continue
            previous_date = max((item.get('observed_on') or '' for item in candidates), default='')
            observed = record.get('observed_on')
            first_seen = record.get('first_seen')
            if record.get('advert') and day(first_seen) and day(previous_date) and day(observed) and first_seen <= previous_date < observed:
                span = (date.fromisoformat(observed) - date.fromisoformat(first_seen)).days
                finding = ('Anúncio reencontrado', f'{span} dias entre observações · {first_seen} a {observed} · {detail}')
                if finding not in seen:
                    rows.append(finding)
                    seen.add(finding)
            for field, label, unit in (('price', 'Preço anunciado alterado', '€'),
                                       ('km', 'Nova leitura anunciada', 'km')):
                before = {item[field] for item in candidates if type(item[field]) is int}
                after = record[field]
                if len(before) == 1 and type(after) is int and after not in before:
                    original = next(iter(before))
                    first = f'{original:,}'.replace(',', ' ')
                    last = f'{after:,}'.replace(',', ' ')
                    change = ''
                    if field == 'price' and original > 0 and after > 0:
                        change = f' · {(after - original) / original:+.1%}'.replace('.', ',')
                    if field == 'km' and after < original and record.get('advert'):
                        label = 'Odómetro anunciado desceu'
                    finding = (label, f'{first} → {last} {unit}{change} · {detail}')
                    if finding not in seen:
                        rows.append(finding)
                        seen.add(finding)
    return rows[:15]


def advance(previous, current):
    """Carry the first observation only through a shared, unambiguous link."""
    updated = {}
    for name, records in current.items():
        if name == 'Fotografias':
            updated[name] = records
            continue
        older = previous.get(name, ())
        updated[name] = []
        for record in records:
            candidates = [item for item in older if set(item['ids']).intersection(record['ids'])]
            observed = record.get('observed_on')
            if len(candidates) == 1 and day(observed):
                match = candidates[0]
                last = match.get('observed_on')
                first = match.get('first_seen') or last
                if day(first) and day(last) and first <= last <= observed:
                    record = dict(record, first_seen=first)
            updated[name].append(record)
    return comparison(previous, updated), {**previous, **updated}


def checkpoint(key, current):
    """Atomic read and update. A missing or failed feed leaves its baseline available."""
    if not current:
        return []
    with database._connection(write=True) as db:
        db.execute('CREATE TABLE IF NOT EXISTS public_query_snapshots '
                   '(vehicle_key TEXT PRIMARY KEY REFERENCES vehicles(vin), data TEXT NOT NULL)')
        row = db.execute('SELECT data FROM public_query_snapshots WHERE vehicle_key=?', (key,)).fetchone()
        older = json.loads(row['data']) if row else {}
        changes, merged = advance(older, current)
        db.execute('INSERT INTO public_query_snapshots VALUES (?, ?) '
                   'ON CONFLICT(vehicle_key) DO UPDATE SET data=excluded.data',
                   (key, json.dumps(merged, ensure_ascii=False)))
    return changes
