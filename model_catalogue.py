"""Independent, public model-image catalogue. No vehicle identifiers are queried.
Refresh on server: python -m model_catalogue
Only exact local model matches; reference photo may represent a different year/trim.
"""
import html, json, os, re, tempfile, unicodedata
from pathlib import Path
from urllib.parse import urlsplit, unquote
import requests
from PIL import Image, ImageOps
import io

UA='CarBot/5.2 (private vehicle reference dashboard)'
QUERY='''SELECT DISTINCT ?model ?label ?manufacturerLabel ?image WHERE {
 VALUES ?type { wd:Q3231690 wd:Q59773381 }
 ?model wdt:P31 ?type; wdt:P176 ?manufacturer; wdt:P18 ?image; rdfs:label ?label .
 ?manufacturer rdfs:label ?manufacturerLabel .
 FILTER(LANG(?label)="en" && LANG(?manufacturerLabel)="en")
} LIMIT 12000'''

def norm(s): return re.sub(r'[^a-z0-9]','',unicodedata.normalize('NFKD',str(s or '')).encode('ascii','ignore').decode().lower())
def path(): return Path(os.getenv('CARBOT_MODEL_CATALOGUE',str(Path(__file__).resolve().parent/'model_catalogue.json')))
def get(url,params,timeout=15):
    with requests.Session() as s:
        s.trust_env=False
        with s.get(url,params=params,headers={'User-Agent':UA,'Accept':'application/json'},timeout=(5,timeout),stream=True,allow_redirects=False) as r:
            if r.status_code!=200: raise ValueError('Catálogo indisponível')
            body=bytearray()
            for part in r.iter_content(65536):
                body.extend(part)
                if len(body)>12_000_000: raise ValueError('Resposta demasiado grande')
            return json.loads(body)

def parse(data):
    result={}
    for b in data['results']['bindings']:
        try:
            label=b['label']['value']; make=b['manufacturerLabel']['value']; image=urlsplit(b['image']['value']); q=b['model']['value']
            if image.hostname!='commons.wikimedia.org' or not image.path.startswith('/wiki/Special:FilePath/') or not re.fullmatch(r'https?://www.wikidata.org/entity/Q\d+',q): continue
            title=unquote(image.path.split('/Special:FilePath/',1)[1]).replace('_',' ')
            if not re.fullmatch(r'[^/\\\x00-\x1f]{1,250}\.(?:jpg|jpeg|png|webp)',title,re.I): continue
            model=norm(label); brand=norm(make)
            if not brand or not model.startswith(brand) or model==brand: continue
            key=brand+':'+model[len(brand):]
            result.setdefault(key,{}).setdefault(q,set()).add(title)
        except (KeyError,TypeError,ValueError): continue
    # Ambiguous distinct models are omitted. Choose a deterministic file for each model.
    return {k: sorted(next(iter(v.values())))[0] for k,v in result.items() if len(v)==1}

def refresh():
    if os.getenv('CONNECTORS_ALLOW_EXTERNAL','1')!='1': raise ValueError('Consultas externas desativadas')
    entries=parse(get('https://query.wikidata.org/sparql',{'query':QUERY,'format':'json'},60))
    if not entries: raise ValueError('Catálogo vazio; anterior preservado')
    p=path(); p.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=p.parent,delete=False) as f:
        tmp=Path(f.name); json.dump(entries,f,ensure_ascii=False)
    try: os.replace(tmp,p)
    finally: tmp.unlink(missing_ok=True)
    return len(entries)

def clean(s): return ' '.join(html.unescape(re.sub(r'<[^>]*>','',str(s or ''))).split())
def lookup(fields):
    """Only query Commons for a filename already in the independently fetched catalogue."""
    if os.getenv('CONNECTORS_ALLOW_EXTERNAL','1')!='1': return None
    try:
        p=path()
        if p.stat().st_size>3_000_000: return None
        entries=json.loads(p.read_text(encoding='utf8')); make=norm(fields.get('make')); model=norm(fields.get('model'))
        title=entries.get(make+':'+model) or (entries.get(make+':'+model[len(make):]) if model.startswith(make) else None)
        if not isinstance(title,str) or not re.fullmatch(r'[^/\\\x00-\x1f]{1,250}\.(?:jpg|jpeg|png|webp)',title,re.I): return None
        data=get('https://commons.wikimedia.org/w/api.php',{'action':'query','format':'json','formatversion':2,'titles':'File:'+title,'prop':'imageinfo','iiprop':'url|extmetadata','iiurlwidth':800})
        page=data['query']['pages'][0]; item=page['imageinfo'][0]; meta=item['extmetadata']; field=lambda k:clean(meta.get(k,{}).get('value'))
        lic=field('LicenseShortName'); license_url=field('LicenseUrl'); artist=field('Attribution') or field('Artist'); credit=field('Credit')
        if not re.fullmatch(r'CC BY(?:-SA)? (?:2\.0|2\.5|3\.0|4\.0)',lic) or not artist: return None
        if not re.fullmatch(r'https?://creativecommons\.org/licenses/(?:by|by-sa)/(?:2\.0|2\.5|3\.0|4\.0)/(?:[a-z-]+/)?',license_url): return None
        url=item.get('thumburl') or item['url']; u=urlsplit(url)
        if u.scheme!='https' or u.hostname!='upload.wikimedia.org' or not u.path.startswith('/wikipedia/commons/'): return None
        from vehicle_photos import download_image
        with Image.open(io.BytesIO(download_image(url))) as im:
            if im.width*im.height>12_000_000: return None
            pic=ImageOps.exif_transpose(im).convert('RGB'); pic.thumbnail((850,600))
        return pic,'Foto ilustrativa do modelo · ano/versão podem diferir',f'{artist[:180]} / Wikimedia Commons · {lic} · {title} (redimensionada) · {license_url}'
    except (OSError,ValueError,TypeError,KeyError,IndexError,requests.RequestException): return None

if __name__=='__main__':
    try: print('MODELOS:',refresh())
    except Exception as e: print('Catálogo indisponível:',type(e).__name__); raise SystemExit(1)
