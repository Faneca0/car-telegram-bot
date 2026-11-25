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
    pass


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
                raise ConnectorError(f"Fonte HTTP {response.status_code}.")
            raw = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                raw.extend(chunk)
                if len(raw) > MAX_RESPONSE:
                    raise ConnectorError("Resposta acima do limite.")
            data = json.loads(raw)
    except (requests.RequestException, ValueError, UnicodeError) as exc:
        # Não propagar URLs com VIN nem respostas remotas para o chat/log.
        raise ConnectorError("Falha de comunicação ou resposta inválida.") from None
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
    key = _cache_key("vpic", vin)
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
                           ("fuel", "FuelTypePrimary"), ("body_class", "BodyClass"),
                           ("transmission", "TransmissionStyle"), ("manufacturer", "Manufacturer"),
                           ("plant_country", "PlantCountry")):
        value = _text(row.get(source))
        if value:
            specs[target] = value
    year = _text(row.get("ModelYear"), 12)
    if re.fullmatch(r"\d{4}", year, re.ASCII) and 1981 <= int(year) <= date.today().year + 2:
        specs["year"] = year
    engine = [specs.get("engine_code", ""), specs.get("fuel", "")]
    cc = _text(row.get("DisplacementCC"), 30)
    try:
        cc_num = float(cc)
        if 0 < cc_num <= 30000:
            engine.append(f"{round(cc_num)} cm³")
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
            "Certidão de inspeções técnicas (pedido autenticado e pago): " + IMT +
            " | Certidão do registo automóvel (pedido próprio): " + IRN))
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
    events.append(_note(kind, identifier, "IMT (consulta manual)", "A vPIC não fornece histórico de inspeções nem quilometragem. Para veículos portugueses, pede a certidão de inspeções: " + IMT))
    return specs, events
