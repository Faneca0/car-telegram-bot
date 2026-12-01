"""Fontes automóveis oficiais para o bot Telegram (Python 3.10+).

API pública: run_all_connectors(kind, identifier) -> (specs, events).
As notas são consultas informativas, nunca leituras de odómetro.
Nenhuma chave API adicional é necessária. Não consulta dados pessoais do IRN.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
from datetime import date

import requests
from database import get_cached_response, set_cached_response

logger = logging.getLogger(__name__)
VIN_RE = re.compile(r"[A-HJ-NPR-Z0-9]{17}", re.ASCII)
# Quatro séries portuguesas: AA-00-AA, 00-AA-00, 00-00-AA, AA-00-00.
PLATE_RE = re.compile(r"(?:[A-Z]{2}\d{2}[A-Z]{2}|\d{2}[A-Z]{2}\d{2}|\d{4}[A-Z]{2}|[A-Z]{2}\d{4})", re.ASCII)
VPIC = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/"
RECALLS = "https://api.nhtsa.gov/recalls/recallsByVehicle"
IMT = "https://www.imt-ip.pt/veiculos/certidoes-de-veiculos/"
IRN = "https://justica.gov.pt/Servicos/Pedir-e-consultar-certidao-permanente-automovel"
RECALL_PORTAL = "https://www.nhtsa.gov/recalls"
TIMEOUT = (4, 10)
MAX_RESPONSE = 2_000_000
UNKNOWN = {"", "n/a", "n/d", "null", "none", "not applicable", "not available", "unknown", "-"}


class ConnectorError(RuntimeError):
    def __init__(self, message='', *, status='unavailable'):
        super().__init__(message)
        self.status = status


def _text(value, limit=160):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    value = " ".join(str(value).split())
    if value.casefold() in UNKNOWN:
        return ""
    return value[:limit]


def _normalize(kind, identifier):
    if not isinstance(kind, str) or not isinstance(identifier, str):
        raise ValueError("Identificador inválido.")
    kind, value = kind.strip().upper(), identifier.strip().upper()
    if kind == "VIN" and VIN_RE.fullmatch(value):
        return kind, value
    if kind == "PLATE" and re.fullmatch(r"[A-Z0-9]{2}(?:[ -]?[A-Z0-9]{2}){2}", value, re.ASCII):
        value = re.sub(r"[ -]", "", value)
        if PLATE_RE.fullmatch(value):
            return kind, "-".join(value[i:i+2] for i in (0, 2, 4))
    raise ValueError("VIN ou matrícula portuguesa inválida.")


def _get_json(url, params):
    # URL fixa e validada; sem redirecionamentos nem envio de credenciais.
    try:
        with requests.get(url, params=params, timeout=TIMEOUT, stream=True,
                          allow_redirects=False, headers={"Accept": "application/json"}) as response:
            if response.status_code != 200:
                status = {401: 'unauthorized', 403: 'unauthorized', 404: 'not_found',
                          408: 'timeout', 429: 'rate', 504: 'timeout'}.get(response.status_code, 'unavailable')
                raise ConnectorError(f"Fonte HTTP {response.status_code}.", status=status)
            raw = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                raw.extend(chunk)
                if len(raw) > MAX_RESPONSE:
                    raise ConnectorError("Resposta acima do limite.")
            data = json.loads(raw)
    except requests.Timeout:
        raise ConnectorError("Tempo de resposta excedido.", status='timeout') from None
    except requests.RequestException:
        raise ConnectorError("Falha de comunicação.", status='communication_error') from None
    except (ValueError, UnicodeError):
        raise ConnectorError("Resposta inválida.", status='invalid_response') from None
    if not isinstance(data, dict):
        raise ConnectorError("Formato de resposta inesperado.")
    return data


def _cache_key(source, *parts):
    digest = hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()
    return f"connectors:v1:{source}:{digest}"


def _cache_get(key, hours):
    try:
        return get_cached_response(key, max_age_hours=hours)
    except (sqlite3.Error, ValueError, TypeError):
        logger.warning("Cache de conectores indisponível para leitura.")
        return None


def _cache_set(key, data):
    try:
        set_cached_response(key, data)
    except (sqlite3.Error, ValueError, TypeError):
        logger.warning("Cache de conectores indisponível para escrita.")


def _note(kind, identifier, source, details):
    # A data corresponde à consulta, não a uma inspeção ou reparação.
    day = date.today().isoformat()
    return {"date": day, "event_date": day, "type": "Consulta informativa",
            "source": source, "details": details[:990], "mileage": None,
            "verified": False, "reliability": "baixa",
            "vin" if kind == "VIN" else "plate": identifier}


def _decode_vin(vin):
    key = _cache_key("vpic-extended-v3", vin)
    cached = _cache_get(key, 168)
    if isinstance(cached, dict) and isinstance(cached.get("specs"), dict) and isinstance(cached.get("note"), str):
        return cached
    data = _get_json(VPIC + vin, {"format": "json"})
    rows = data.get("Results")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ConnectorError("Descodificação sem resultado utilizável.")
    row = rows[0]
    if _text(row.get("VIN")).upper() != vin:
        raise ConnectorError("Identidade da resposta incompatível.")
    code = _text(row.get("ErrorCode"), 60)
    # 0 = descodificação sem erros; 1 = dígito de controlo incorreto.
    # VINs europeus nem sempre usam a regra de controlo dos EUA. Neste caso
    # os dados são apenas indicativos. Outros erros não promovem dados incertos.
    codes = {c.strip() for c in code.split(",") if c.strip()}
    if not codes or not codes <= {"0", "1"}:
        return {"specs": {}, "note": "Descodificação incompleta ou não validada pela vPIC. Confirma os dados no DUA e com o fabricante."}
    specs = {}
    for target, source in (("make", "Make"), ("model", "Model"), ("engine_code", "EngineModel"),
                           ("fuel", "FuelTypePrimary"), ("vehicle_type", "VehicleType"), ("body_class", "BodyClass"),
                           ("transmission", "TransmissionStyle"), ("manufacturer", "Manufacturer"),
                           ("plant_country", "PlantCountry"), ("drive_type", "DriveType"),
                           ("version", "Trim"), ("series", "Series"), ("electrification", "ElectrificationLevel"),
                           ("battery_type", "BatteryType"), ("gross_weight_class", "GVWR")):
        value = _text(row.get(source))
        if value:
            specs[target] = value
    equipment_status = {"standard": "De série", "optional": "Opcional", "not available": "Indisponível"}
    for name, key in (("abs", "ABS"), ("esc", "ESC"), ("traction_control", "TractionControl"),
                      ("automatic_braking", "CIB"), ("blind_spot", "BlindSpotMon"),
                      ("lane_departure_warning", "LaneDepartureWarning")):
        status = equipment_status.get(_text(row.get(key), 20).casefold())
        if status:
            specs[name] = status
    year = _text(row.get("ModelYear"), 12)
    if re.fullmatch(r"\d{4}", year, re.ASCII) and 1981 <= int(year) <= date.today().year + 2:
        specs["year"] = year
    engine = [specs.get("engine_code", ""), specs.get("fuel", "")]
    cc = _text(row.get("DisplacementCC"), 30)
    try:
        cc_num = float(cc)
        if 0 < cc_num <= 30000:
            engine.append(f"{round(cc_num)} cm³")
            specs["engine_size"] = round(cc_num)
    except (ValueError, OverflowError):
        pass
    for target, source, lo, hi in (("doors","Doors",2,6),("seats","Seats",1,100),("cylinders","EngineCylinders",1,24),("transmission_speeds","TransmissionSpeeds",1,20),("power_hp","EngineHP",1,2500),("power_kw","EngineKW",1,2000)):
        raw = _text(row.get(source), 20)
        try:
            n = float(raw)
            if lo <= n <= hi and (target.startswith("power_") or n.is_integer()): specs[target] = round(n,1) if not n.is_integer() else int(n)
        except (ValueError, OverflowError): pass
    for target, field, maximum, factor in (
        ('battery_kwh', 'BatteryKWh', 1500, 1),
        ('charger_kw', 'ChargerPowerKW', 1000, 1),
        ('wheelbase_mm', 'WheelBaseShort', 500, 25.4),
    ):
        try:
            value = float(_text(row.get(field), 20))
            if 0 < value <= maximum:
                specs[target] = round(value * factor, 1)
        except (ValueError, OverflowError):
            pass
    if any(engine):
        specs["engine"] = " / ".join(dict.fromkeys(x for x in engine if x))
    if specs.get("plant_country"):
        specs["country"] = "Fabrico: " + specs["plant_country"]
    if not specs:
        return {"specs": {}, "note": "A vPIC não devolveu dados técnicos utilizáveis."}
    specs["specs_source"] = "NHTSA vPIC (EUA; identificação indicativa)"
    specs["vpic_error_code"] = code
    note = ("Dados técnicos indicativos da vPIC (cobertura sobretudo EUA). Ano = ano-modelo, não primeira matrícula; país = fabrico, não origem de importação. "
            "Não comprova identidade física, quilometragem ou histórico.")
    if "1" in codes:
        note += " Dígito de controlo não validado pela regra dos EUA; confirma no DUA."
    result = {"specs": specs, "note": note}
    _cache_set(key, result)
    return result


def _recall_summary(make, model, year):
    key = _cache_key("recalls", make.casefold(), model.casefold(), year)
    cached = _cache_get(key, 24)
    if isinstance(cached, str) and cached:
        return cached
    data = _get_json(RECALLS, {"make": make, "model": model, "modelYear": year})
    rows = data.get("results")
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ConnectorError("Resposta de campanhas inválida.")
    count = data.get("Count", data.get("count"))
    if count is not None and (type(count) is not int or count != len(rows)):
        raise ConnectorError("Contagem de campanhas inconsistente.")
    campaigns = {}
    for row in rows:
        number = _text(row.get("NHTSACampaignNumber"), 30)
        component = _text(row.get("Component"), 100)
        if number:
            campaigns.setdefault(number, component)
    if rows and not campaigns:
        raise ConnectorError("Campanhas sem identificador utilizável.")
    note = f"Consulta por marca/modelo/ano (mercado EUA): {len(campaigns)} campanhas identificadas. "
    if campaigns:
        note += "; ".join(f"{n}: {c}" if c else n for n, c in sorted(campaigns.items())[:4]) + ". "
        if len(campaigns) > 4:
            note += f"Mais {len(campaigns)-4} no portal. "
    note += "Não confirma aplicação ao VIN, reparações pendentes ou ausência de recolhas europeias. Confirma com a marca. " + RECALL_PORTAL
    _cache_set(key, note)
    return note


def run_all_connectors(kind, identifier):
    """Retorna apenas dados realmente obtidos e notas com limitações explícitas.

    CONNECTORS_ALLOW_EXTERNAL=0 desativa pedidos externos. Por omissão, o VIN
    é enviado à NHTSA quando o utilizador pede a sua consulta; nunca se envia
    a matrícula portuguesa, documentos ou dados Telegram. A cache contém só
    resultados públicos técnicos, não dados do histórico privado.
    """
    kind, identifier = _normalize(kind, identifier)
    specs, events = {}, []
    if kind == "PLATE":
        events.append(_note(kind, identifier, "IMT / IRN (consulta manual)",
            "Não foi consultada uma base de dados de matrículas. Envia o VIN ou o DUA para identificação. "
            "Consultas manuais gratuitas: https://checkviatura.pt/ (dados indicativos), "
            "https://www.imt-ip.pt/matriculas-canceladas/ (cancelamento) e "
            "https://www.asf.com.pt/pt/web/site-fga/verificar-matr%C3%ADcula (seguro)."))
        return specs, events
    if os.getenv("CONNECTORS_ALLOW_EXTERNAL", "1").strip().lower() not in {"1", "true", "yes", "on"}:
        return specs, [_note(kind, identifier, "Configuração local", "Consultas externas desativadas. Envia documentação para análise local.")]
    try:
        decoded = _decode_vin(identifier)
        specs = decoded["specs"]
        events.append(_note(kind, identifier, "NHTSA vPIC", decoded["note"]))
    except ConnectorError:
        events.append(_note(kind, identifier, "NHTSA vPIC", "Fonte indisponível ou resposta inválida. Não foi possível obter identificação técnica; tenta novamente ou envia o DUA."))
    if all(specs.get(k) for k in ("make", "model", "year")):
        try:
            note = _recall_summary(specs["make"], specs["model"], specs["year"])
        except ConnectorError:
            note = "Consulta de campanhas indisponível. Não é possível concluir se existem campanhas aplicáveis. " + RECALL_PORTAL
        events.append(_note(kind, identifier, "NHTSA — recolhas por modelo", note))
    else:
        events.append(_note(kind, identifier, "Campanhas de recolha", "Sem identificação técnica suficiente para pesquisa por modelo. Confirma o VIN diretamente com o fabricante."))
    events.append(_note(kind, identifier, "IMT (consulta manual)", "A vPIC não fornece histórico de inspeções nem quilometragem. Envia documentos que já possuas; não é necessário comprar relatórios para utilizar o bot."))
    return specs, events


# API pública sem chave: https://transparent.pt/pt/api (CC BY 4.0).
MARKET_API = 'https://transparent.pt/api/public/valuation'
MARKET_REFS = 'https://transparent.pt/api/public/car_refs'


def estimate_market(make, model, year, km):
    if os.getenv('CONNECTORS_ALLOW_EXTERNAL','1').strip().lower() not in {'1','true','yes','on'}:
        raise ConnectorError('Consultas externas desativadas.')
    if not all(isinstance(x,str) and 1 <= len(x.strip()) <= 60 and all(c.isalnum() or c in ' .-+' for c in x) for x in (make,model)):
        raise ValueError('Marca ou modelo inválidos.')
    if type(year) is not int or not 1950 <= year <= date.today().year+1 or type(km) is not int or not 0 <= km <= 1_000_000:
        raise ValueError('Ano ou quilometragem inválidos.')
    make,model=make.strip(),model.strip()
    key=_cache_key('market-v1',make.casefold(),model.casefold(),year,km)
    cached=_cache_get(key,12)
    if isinstance(cached,dict) and type(cached.get('found')) is bool:
        return cached
    # Usa a grafia oficial do fornecedor, sem adivinhar equivalências de versões.
    def refs(params, field):
        refkey=_cache_key('market-refs',field,params)
        vals=_cache_get(refkey,168)
        if not isinstance(vals,list):
            vals=_get_json(MARKET_REFS,params).get(field)
            if not isinstance(vals,list) or not vals or any(not isinstance(v,str) for v in vals):
                raise ConnectorError('Lista de modelos indisponível.')
            _cache_set(refkey,vals)
        return vals
    makes=refs({},'makes')
    make=next((m for m in makes if m.casefold()==make.casefold()),None)
    if not make:
        raise ValueError('Marca não reconhecida pelo fornecedor.')
    models=refs({'make':make},'models')
    exact=next((m for m in models if m.casefold()==model.casefold()),None)
    if not exact:
        suggestions=[m for m in models if model.casefold().startswith(m.casefold()) or m.casefold().startswith(model.casefold())][:8]
        raise ValueError('Modelo não reconhecido. '+('Experimenta: '+', '.join(suggestions) if suggestions else 'Modelos disponíveis (amostra): '+', '.join(models[:12])))
    data=_get_json(MARKET_API,{'make':make,'model':exact,'year':year,'km':km})
    if type(data.get('found')) is not bool or type(data.get('comps')) is not int or data['comps']<0:
        raise ConnectorError('Resposta de mercado inválida.')
    result={'found':data['found'],'comps':data['comps'],'make':make,'model':exact}
    if data['found']:
        prices=[data.get(k) for k in ('low','median','high')]
        if any(type(p) is not int or not 0<p<=10_000_000 for p in prices) or prices!=sorted(prices) or data['comps']<1:
            raise ConnectorError('Intervalo de mercado inválido.')
        result.update(zip(('low','median','high'),prices))
        result['rough']=data.get('rough') is not False or data['comps']<5
        result['match_level']=data.get('match_level') if type(data.get('match_level')) is int else None
    _cache_set(key,result)
    return result
