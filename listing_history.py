"""Conservative extraction of public Portuguese classified-search snippets.
No scraping, AI inference, additional API calls or storage. Not verified history.
"""
from datetime import date, datetime
import re
import unicodedata
from urllib.parse import urlsplit

# Only known individual listing URL shapes; deliberately reject search/category pages.
SITES = {
    'standvirtual.com': ('Standvirtual', r'/(?:carros|motos)/anuncio/[^/]+'),
    'olx.pt': ('OLX', r'/d/anuncio/[^/]+'),
    'custojusto.pt': ('CustoJusto', r'/(?:[^/]+/){1,5}[^/]+-\d{5,}'),
}
PLATES = re.compile(r'(?<![A-Z0-9])(?:[A-Z]{2}[- ]?[0-9]{2}[- ]?[A-Z]{2}|[0-9]{2}[- ]?[A-Z]{2}[- ]?[0-9]{2}|[0-9]{2}[- ]?[0-9]{2}[- ]?[A-Z]{2}|[A-Z]{2}[- ]?[0-9]{2}[- ]?[0-9]{2})(?![A-Z0-9])', re.ASCII)
NUM = r'(?:\d{1,3}(?:[ .\u00a0\u202f]\d{3})+|\d{1,7})'
PRICE = re.compile(r'(?<![\w.,])(?:preço|preco|valor de venda)\s*[:=]?\s*(' + NUM + r')(?:[,.]00)?\s*(?:€|EUR)(?!\w)', re.I)
DAMAGE = re.compile(r'(?im)^\s*(?:dano principal|danos declarados)\s*[:=]\s*'
                    r'(frontal|traseir[oa]|lateral|estrutural|inunda[cç][aã]o|inc[eê]ndio|capotamento|granizo)\s*$')
SALVAGE_STATUS = re.compile(
    r'(?im)^[ \t]*(?:estado(?: do ve[ií]culo)?|condi[cç][aã]o(?: do ve[ií]culo)?)'
    r'[ \t]*[:=][ \t]*(sinistrad[oa]|salvado|perda total)[ \t]*$'
)
TOTAL_LOSS = re.compile(r'(?im)^[ \t]*perda total[ \t]*[:=][ \t]*(sim|n[aã]o)[ \t]*$')
KM = re.compile(r'(?<!\w)(?:quilometragem|quilómetros|quilometros|kilometragem|odómetro|odometro)\s*[:=]?\s*(' + NUM + r')\s*km\b', re.I)
ANY_PRICE = re.compile(r'(?<![\w.,])(' + NUM + r')(?:[,.]00)?\s*(?:€|EUR)(?!\w)', re.I)
ANY_KM = re.compile(r'(?<![\w.,])(' + NUM + r')\s*km\b', re.I)
DATED = re.compile(r'\b(?:publicado em|data de publicação|anunciado em)\s*[:=]?\s*(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})(?!\d)', re.I)

def other_plates(block, plate):
    # 1598 cm³ is an engine capacity, not a 15-98-CM registration.
    text=block.upper()
    return {re.sub(r'[- ]','',m.group()) for m in PLATES.finditer(text)
            if not (m.group().endswith(' CM') and text[m.end():m.end()+1]=='³')}-{plate}

def site(url):
    try:
        u = urlsplit(url)
        host = u.hostname or ''
        if u.scheme != 'https' or u.username or u.password or u.port not in (None, 443):
            return None
        host = host.removeprefix('www.')
        if host not in SITES or not re.fullmatch(SITES[host][1], u.path.rstrip('/')):
            return None
        return SITES[host][0], host + u.path.rstrip('/')
    except (ValueError, TypeError, AttributeError):
        return None

def integer(text):
    return int(re.sub(r'\D', '', text))

def unique_number(pattern, text, low, high):
    values = {integer(x) for x in pattern.findall(text)}
    if len(values) == 1:
        v = next(iter(values))
        if low <= v <= high:
            return v
    return None

def published(text):
    values = set()
    for raw in DATED.findall(text):
        try:
            d = datetime.strptime(raw, '%d/%m/%Y' if '/' in raw else '%Y-%m-%d').date()
            if date(1990,1,1) <= d <= date.today():
                values.add(d.isoformat())
        except ValueError:
            continue
    return next(iter(values)) if len(values) == 1 else None

def publication_signals(block, entry):
    plain = unicodedata.normalize('NFKD', block.casefold())
    words = re.findall(r'[a-z0-9]+', ''.join(ch for ch in plain if not unicodedata.combining(ch)))
    images = set()
    for image in (entry.get('images') or [])[:12]:
        url = image.get('url') if isinstance(image, dict) else image
        try:
            parsed = urlsplit(url)
            if parsed.scheme == 'https' and parsed.hostname and parsed.path not in ('', '/'):
                images.add((parsed.hostname, parsed.path))
        except (ValueError, TypeError, AttributeError):
            continue
    return ' '.join(words), images


def same_publication(first, second):
    text_a, images_a = first
    text_b, images_b = second
    if text_a == text_b or images_a & images_b:
        return True
    words_a, words_b = text_a.split(), text_b.split()
    if min(len(words_a), len(words_b)) < 12:
        return False
    a = set(zip(words_a, words_a[1:], words_a[2:]))
    b = set(zip(words_b, words_b[1:], words_b[2:]))
    return len(a & b) / len(a | b) >= 0.8


def publication_groups(entries):
    groups = []
    for entry in entries:
        related = [group for group in groups if any(entry[0] == item[0] or
                   same_publication(entry[1], item[1]) for item in group)]
        group = [entry]
        for previous in related:
            groups.remove(previous)
            group.extend(previous)
        groups.append(group)
    return groups


def extract(payloads, plate):
    from vehicle_photos import plate_value, plate_match
    p = plate_value(plate)
    records = {}
    signals = {}
    conflicted = set()
    # Require explicit plate label, not only a search query, title or generic photo.
    label = re.compile(r'\bmatr[ií]cula\s*[:=]?\s*' + r'[ \-–—]?'.join(p[i:i+2] for i in (0,2,4)) + r'(?![A-Z0-9])', re.I | re.ASCII)
    for payload in payloads:
        for row in payload.get('results', [])[:12]:
            if not isinstance(row, dict):
                continue
            src = site(row.get('url'))
            if not src or src[1] in conflicted:
                continue
            # Prefer full page text when available; retain the exact plate, single-block and conflict checks.
            raw=row.get('raw_content')
            content=raw if isinstance(raw,str) and 0<len(raw)<=100000 else row.get('content')
            if not isinstance(content,str) or len(content)>100000: continue
            content = content.replace('–','-').replace('—','-')
            # Do not combine snippets from separate blocks or results.
            for block in re.split(r'\n\s*\n|\.{3}|…', content):
                if len(block) > 1200 or not label.search(block) or not plate_match(block,p):
                    continue
                # Reject blocks naming multiple distinct plates.
                if other_plates(block,p):
                    continue
                # Avoid financing/monthly prices, ranges and multi-vehicle comparisons.
                price = None if re.search(r'\b(?:prestação|mensal|financiamento|desde|a partir de|comparação)\b|/m[eê]s', block, re.I) else unique_number(PRICE,block,500,500000)
                km = unique_number(KM,block,0,1500000)
                if price is not None and {integer(x) for x in ANY_PRICE.findall(block)} != {price}:
                    price = None
                if km is not None and {integer(x) for x in ANY_KM.findall(block)} != {km}:
                    km = None
                d = published(block)
                damage = {value.casefold() for value in DAMAGE.findall(block)}
                status = {value.casefold() for value in SALVAGE_STATUS.findall(block)}
                flags = {value.casefold() for value in TOTAL_LOSS.findall(block)}
                if flags == {'sim'}:
                    status.add('perda total')
                elif flags:
                    status.discard('perda total')
                total_loss = 'perda total' in status and (len(status) == 1 or flags == {'sim'})
                if not damage and len(status) == 1:
                    damage = status
                if re.search(r'\b(?:sem (?:danos|sinistros)|n[aã]o (?:teve|tem|sofreu|foi)|exemplo|comparação)\b', block, re.I):
                    damage.clear()
                    total_loss = False
                if price is None and km is None and len(damage) != 1 and not total_loss:
                    continue
                item = {'source':src[0], 'price':price, 'km':km, 'date':d}
                if len(damage) == 1:
                    item['damage'] = damage.pop()
                if total_loss and item.get('damage') != 'perda total':
                    item['loss'] = 'perda total'
                if src[1] in records and records[src[1]] != item:
                    records.pop(src[1]); conflicted.add(src[1]); break
                records[src[1]] = item
                signals[src[1]] = publication_signals(block, row)
    observations = []
    for group in publication_groups([(key, signals[key]) for key in records]):
        distinct = {}
        for key, _ in group:
            item = records[key]
            fingerprint = tuple(item.get(field) for field in ('date', 'km', 'price', 'damage', 'loss'))
            distinct.setdefault(fingerprint, []).append(key)
        for keys in distinct.values():
            keys = sorted(keys)
            item = dict(records[keys[0]])
            item['sources'] = [(records[key]['source'], 'https://' + key) for key in keys]
            observations.append(item)
    return observations[:8]

def summary(result):
    lines = ['ANÚNCIOS PÚBLICOS — PORTUGAL']
    if result.get('status') not in ('ok','partial'):
        return lines[0]+'\nPesquisa indisponível nesta consulta.'
    rows = result.get('listings',[])
    if not rows:
        return lines[0]+'\nSem anúncios com matrícula explícita e preço ou quilometragem utilizável nesta pesquisa. Não significa que nunca tenha sido anunciado.'
    for i,row in enumerate(sorted(rows,key=lambda r:r['date'] or '',reverse=True),1):
        lines.append(f"{i}. {row['source']} · {row['date'] or 'Data de publicação não apurada'}")
        if row['price'] is not None: lines.append('   Preço anunciado: '+f"{row['price']:,}".replace(',',' ')+' €')
        if row['km'] is not None: lines.append('   Quilometragem anunciada: '+f"{row['km']:,}".replace(',',' ')+' km')
    dated = [r for r in rows if r['date'] and r['km'] is not None]
    if any(a['date']<b['date'] and a['km']>b['km'] for a in dated for b in dated):
        lines.append('Atenção: existem valores anunciados que diminuem entre datas. Confirmar documentos; não prova adulteração.')
    if result['status']=='partial': lines.append('Pesquisa parcial.')
    lines.append('Fonte: excertos indexados pela Tavily, não verificados na página original. Não comprovam venda, identidade, data ou quilometragem real.')
    return '\n'.join(lines)
