"""Pesquisa pública por matrícula PT; não certifica identidade, danos ou data."""
from __future__ import annotations
import hashlib
import http.client
import io
import logging
import ipaddress
import os
import re
import socket
import sqlite3
import ssl
import time
import warnings
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urljoin
import requests
import listing_history
from research_metrics import credited
import investigation_pt
from PIL import Image, ImageOps

PLATE = re.compile(r'(?:[A-Z]{2}[0-9]{2}[A-Z]{2}|[0-9]{2}[A-Z]{2}[0-9]{2}|[0-9]{4}[A-Z]{2}|[A-Z]{2}[0-9]{4})', re.ASCII)
MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 12_000_000
MAX_CANDIDATES = 10
MAX_PHOTOS = 3
WINDOW = 31 * 86400


def configuration_status():
    if any(os.getenv(key) != '1' for key in ('TAVILY_ENABLED', 'TAVILY_FREE_ONLY', 'CONNECTORS_ALLOW_EXTERNAL')):
        return 'disabled'
    return 'ok' if os.getenv('TAVILY_API_KEY', '').strip() else 'missing_credentials'


def enabled():
    return configuration_status() == 'ok'


def plate_value(value):
    p = re.sub(r'[ -]', '', str(value).upper())
    if not PLATE.fullmatch(p):
        raise ValueError('Matrícula PT inválida')
    return p


def plate_match(text, plate):
    p = plate_value(plate)
    pattern = r'(?<![A-Z0-9])' + r'[ \t\-–—]?'.join(p[i:i+2] for i in (0, 2, 4)) + r'(?![A-Z0-9])'
    return bool(re.search(pattern, str(text).upper(), re.ASCII))


def reserve_credit():
    # Persistent rolling window; charge attempts before network, including failures.
    path = Path(os.getenv('TAVILY_QUOTA_DB') or (Path.home() / '.config/carbot/tavily_quota.sqlite3'))
    try:
        limit = max(0, min(800, int(os.getenv('TAVILY_CREDIT_LIMIT', '800'))))
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS attempts (ts REAL NOT NULL)')
            now = time.time()
            db.execute('DELETE FROM attempts WHERE ts < ?', (now-WINDOW,))
            if db.execute('SELECT count(*) FROM attempts').fetchone()[0] >= limit:
                return False
            db.execute('INSERT INTO attempts VALUES (?)', (now,))
        return True
    except (ValueError, OSError, sqlite3.Error):
        return False


def search(variant, strategy='general'):
    p=plate_value(variant)
    queries={
        'general': (f'"{variant}"', []),
        'listings': (f'"{variant}" venda carro moto', ['standvirtual.com','olx.pt','custojusto.pt']),
        'auctions': (f'"{variant}" leilão salvado veículo Portugal', []),
        'specifications': (f'"{variant}" matrícula marca modelo cilindrada', ['standvirtual.com','olx.pt','custojusto.pt']),
    }
    query,domains=queries[strategy]
    if strategy == 'listings':
        query = f'"{variant}" (venda carro moto OR sinistrado OR salvado)'
    elif strategy == 'auctions':
        query = f'"{variant}" (leilão OR salvado OR sinistrado OR "perda total") Portugal'
    if not enabled():
        return 'disabled', {}
    if not reserve_credit():
        return 'quota', {}
    try:
        with requests.Session() as session:
            session.trust_env = False
            r = session.post('https://api.tavily.com/search', headers={'Authorization': 'Bearer '+os.environ['TAVILY_API_KEY'].strip()}, json={
                'query': query, 'topic': 'general', 'include_domains': domains,
                'search_depth': 'basic', 'auto_parameters': False, 'max_results': 12, 'country': 'portugal',
                'include_images': True, 'include_image_descriptions': True, 'include_answer': False,
                'include_raw_content': 'text' if strategy in ('listings','specifications','auctions') else False, 'include_usage': True, 'safe_search': True}, timeout=(6, 18), allow_redirects=False)
            if r.status_code != 200:
                return {401:'auth',403:'auth',429:'rate',432:'quota',433:'quota'}.get(r.status_code,'unavailable'), {}
            data = r.json()
            if not isinstance(data, dict) or not isinstance(data.get('results'), list):
                return 'unavailable', {}
            usage = data.get('usage') or {}
            if isinstance(usage, dict) and usage.get('credits', 1) != 1:
                return 'unavailable', {}
            return 'ok', data
    except requests.Timeout:
        return 'timeout', {}
    except requests.RequestException:
        return 'communication_error', {}
    except ValueError:
        return 'invalid_response', {}


def public_url(url):
    if not isinstance(url, str) or len(url)>2000 or any(ord(c)<33 or ord(c)>126 for c in url):
        raise ValueError('URL inválido')
    u = urlsplit(url)
    if u.scheme != 'https' or not u.hostname or u.username or u.password or u.port not in (None,443):
        raise ValueError('URL não permitido')
    if not re.fullmatch(r'[a-zA-Z0-9.-]+',u.hostname) or '.' not in u.hostname:
        raise ValueError('Host inválido')
    return u


def public_ip(host):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
    if not ips or any(not a.is_global or a.is_multicast or a.is_reserved or a.is_loopback or a.is_link_local for a in ips):
        raise ValueError('Rede não pública')
    return str(ips[0])


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, ip):
        super().__init__(host, port=443, timeout=5, context=ssl.create_default_context())
        self.ip = ip
    def connect(self):
        sock = socket.create_connection((self.ip,443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


class ImageFetchError(ValueError):
    pass


def download_image(url):
    # Each redirect is revalidated and DNS-pinned; never bypass access restrictions.
    for hop in range(3):
        u = public_url(url)
        conn = PinnedHTTPS(u.hostname, public_ip(u.hostname))
        try:
            path = (u.path or '/') + ('?'+u.query if u.query else '')
            conn.request('GET', path, headers={'User-Agent':'CarBot/5.4', 'Accept':'image/jpeg,image/png,image/webp,image/avif', 'Accept-Encoding':'identity'})
            r = conn.getresponse()
            if r.status in (301,302,303,307,308):
                target=r.getheader('Location')
                if not target or hop==2: raise ImageFetchError('redirect_limit')
                url=urljoin(url,target)
                continue
            if r.status != 200: raise ImageFetchError('http_'+str(r.status))
            if r.getheader('Content-Type','').split(';')[0].strip().lower() not in ('image/jpeg','image/jpg','image/png','image/webp','application/octet-stream','image/avif'):
                raise ImageFetchError('mime')
            length=r.getheader('Content-Length')
            if length is not None and not 0<int(length)<=MAX_BYTES: raise ImageFetchError('size')
            data=bytearray(); deadline=time.monotonic()+8
            while True:
                if time.monotonic()>deadline: raise TimeoutError('Limite de tempo')
                chunk=r.read1(min(65536,MAX_BYTES+1-len(data)))
                if not chunk: break
                data.extend(chunk)
                if len(data)>MAX_BYTES: raise ImageFetchError('size')
            return bytes(data)
        finally:
            conn.close()
    raise ImageFetchError('redirect_limit')


def verify_image(data, plate):
    import pytesseract
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as original:
            if original.format not in ('JPEG','PNG','WEBP','AVIF') or original.width*original.height>MAX_PIXELS or getattr(original,'is_animated',False):
                return None
            im = ImageOps.exif_transpose(original).convert('RGB')
    im.thumbnail((2200,2200))
    gray = ImageOps.autocontrast(ImageOps.grayscale(im))
    # No fuzzy corrections or model-only matching; text can still be coincidental.
    text = pytesseract.image_to_string(gray, lang='eng', config='--psm 11', timeout=5)
    if not plate_match(text, plate):
        # Second pass on the original resolution (bounded). No fuzzy matching.
        alt=ImageOps.autocontrast(gray.resize((min(gray.width*2,2400),min(gray.height*2,2400))))
        text=pytesseract.image_to_string(alt,lang='eng',config='--psm 6',timeout=5)
        if not plate_match(text,plate): return None
    im.thumbnail((1600,1600))
    buf = io.BytesIO()
    im.save(buf,format='JPEG',quality=88)  # no EXIF, no generation
    return buf.getvalue()


def candidates(payloads, plate, *, origins=None):
    seen = set()
    items = []
    def add(image, source=None, page=None):
        url = image.get('url') if isinstance(image,dict) else image
        try:
            u = public_url(url)
        except ValueError:
            return
        if origins is not None and page:
            site = listing_history.site(page)
            if site:
                origins.setdefault(url, set()).add("https://" + site[1])
        if url in seen:
            return
        seen.add(url)
        items.append((url,source or u.hostname))
    mentions = set()
    # First page-specific images from results explicitly mentioning the plate.
    for p in payloads:
        for row in p.get('results',[])[:12]:
            if not isinstance(row,dict) or not any(plate_match(row.get(k,''),plate) for k in ('title','content','raw_content')):
                continue
            try:
                u = public_url(row.get('url'))
            except ValueError:
                continue
            mentions.add(row['url'])
            for image in (row.get('images') or [])[:12]:
                add(image,u.hostname,row['url'])
    # Generic search images are only candidates, never evidence by themselves.
    for p in payloads:
        for image in (p.get('images') or [])[:20]:
            add(image)
    return items[:MAX_CANDIDATES],len(mentions)


def collect(plate):
    p = plate_value(plate)
    variants = ['-'.join(p[i:i+2] for i in (0,2,4)), p]
    payloads=[]; statuses=[]; attempts=[]
    for variant,strategy in [(variants[0],'general'),(variants[1],'general'),(variants[0],'listings'),(variants[1],'adaptive')]:
        # Use the fourth credit for the remaining information gap. Only user-supplied plate leaves the server.
        if strategy=='adaptive':
            strategy='specifications' if listing_history.extract(payloads,p) else 'auctions'
        status,data=search(variant,strategy)
        statuses.append(status)
        attempts.append({'status': status, 'credits': credited(data)})
        if status=='ok':
            payloads.append(data)
        else:
            break
    listings = listing_history.extract(payloads, p)
    listing_dates = {}
    for entry in listings:
        for _, link in entry.get('sources', ()):
            if entry.get('date'):
                listing_dates.setdefault(link, set()).add(entry['date'])
    origins = {}
    items, mentions = candidates(payloads, p, origins=origins)
    photos=[]; hashes=set(); verified_hashes=set(); failures=0; checked=0; errors={}; downloaded=0; no_match=0
    for url,source in items:
        if len(photos)>=MAX_PHOTOS:
            break
        try:
            data=download_image(url)
            downloaded+=1
            digest=hashlib.sha256(data).digest()
            if digest in hashes:
                continue
            hashes.add(digest)
            image=verify_image(data,p)
            checked+=1
            if image:
                digest = hashlib.sha256(image).digest()
                if digest not in verified_hashes:
                    verified_hashes.add(digest)
                    photo = {'data': image, 'source': source}
                    linked = sorted(origins.get(url, set()).intersection(listing_dates))
                    dates = set().union(*(listing_dates[link] for link in linked))
                    if len(dates) == 1:
                        photo['published_on'] = next(iter(dates))
                        photo['listing_url'] = linked[0]
                    photos.append(photo)
            else:
                no_match+=1
        except Exception as exc:
            failures+=1
            reason=str(exc) if isinstance(exc,ImageFetchError) else type(exc).__name__
            errors[reason]=errors.get(reason,0)+1
    logging.getLogger(__name__).info('Tavily pedidos=%d estados=%s menções=%d candidatos=%d transferidos=%d OCR=%d fotos=%d erros=%s',len(statuses),statuses,mentions,len(items),downloaded,checked,len(photos),errors)
    photos.sort(key=lambda photo: (not photo.get('published_on'), photo.get('published_on') or ''))
    vin_sources = investigation_pt.public_vin_sources(payloads, p)
    return {'status':statuses[-1] if not payloads else ('ok' if all(s=='ok' for s in statuses) else 'partial'), 'photos':photos,'listings':listings,'technical_evidence':investigation_pt.extract(payloads,p),'public_vins':sorted(vin_sources),'public_vin_sources':{vin:sorted(sources) for vin,sources in vin_sources.items()},'mentions':mentions,'checked':checked,'no_match':no_match,'failures':failures,'candidate_count':len(items),'downloaded':downloaded,'errors':errors,'search_count':len(statuses),'consulted':date.today().isoformat(),'attempts':attempts}


def summary(result):
    status=result['status']
    if status not in ('ok','partial'):
        return 'Fotografias públicas — '+{'disabled':'consulta desativada ou não configurada.','auth':'chave rejeitada pela Tavily.','rate':'limite temporário da Tavily.','quota':'limite de créditos atingido ou não verificável.'}.get(status,'pesquisa indisponível.')
    text=(f"FOTOGRAFIAS PÚBLICAS\nFotografias com matrícula lida por OCR: {len(result['photos'])}\n"
          f"Páginas com menção textual à matrícula: {result['mentions']}\nImagens analisadas: {result['checked']}\n"
          f"Imagens que não foi possível analisar: {result['failures']}")
    if status=='partial': text+='\nPesquisa parcial.'
    if not result['photos']: text+='\nNenhuma fotografia com correspondência OCR encontrada nesta consulta.'
    return text+'\nCorrespondência indicativa, não certifica identidade, data, acidente ou ausência de danos. Fonte: pesquisa pública Tavily.'
