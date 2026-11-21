from datetime import datetime
import requests
from database import get_cached_response, set_cached_response


class BaseConnector:
    name = "Base"
    reliability = "media"

    def collect(self, kind: str, identifier: str):
        return {"specs": {}, "events": []}


class NhtsaVinConnector(BaseConnector):
    """Consulta gratuita à base vPIC da NHTSA para dados técnicos do VIN."""

    name = "NHTSA vPIC (Gratuita)"
    reliability = "alta"

    def collect(self, kind: str, identifier: str):
        if kind != "VIN":
            return {"specs": {}, "events": []}

        cache_key = f"nhtsa_vin:{identifier}"
        cached = get_cached_response(cache_key, max_age_hours=168)
        if cached:
            return cached

        url = f"https://vpic.nhtsa.dot.gov/api/vehicles/decodevinvalues/{identifier}?format=json"
        try:
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
            data = resp.json().get("Results", [{}])[0]

            displacement = (data.get("DisplacementL") or "").strip()
            fuel = (data.get("FuelTypePrimary") or "").strip()
            engine_parts = [p for p in [f"{displacement}L" if displacement else "", fuel] if p]

            specs = {
                "make": (data.get("Make") or "").strip() or "Desconhecida",
                "model": (data.get("Model") or "").strip() or "Desconhecido",
                "year": (data.get("ModelYear") or "").strip() or "N/D",
                "engine": " ".join(engine_parts) or "N/D",
                "country": (data.get("PlantCountry") or "").strip() or "N/D",
                "body": (data.get("BodyClass") or "").strip() or "N/D",
            }
            result = {
                "specs": specs,
                "events": [
                    {
                        "date": datetime.now().strftime("%Y-%m-%d"),
                        "type": "Especificacao VIN",
                        "mileage": None,
                        "source": self.name,
                        "reliability": self.reliability,
                        "details": f"{specs['make']} {specs['model']} ({specs['year']}) | {specs['engine']} | {specs['body']}",
                    }
                ],
            }
            set_cached_response(cache_key, result)
            return result
        except Exception as e:
            return {
                "specs": {
                    "make": "N/D",
                    "model": "N/D",
                    "year": "N/D",
                    "engine": "N/D",
                    "country": "N/D",
                },
                "events": [
                    {
                        "date": datetime.now().strftime("%Y-%m-%d"),
                        "type": "Aviso Fonte",
                        "mileage": None,
                        "source": self.name,
                        "reliability": "baixa",
                        "details": f"Falha na consulta gratuita de VIN: {e}",
                    }
                ],
            }


class NhtsaRecallsConnector(BaseConnector):
    """Consulta gratuita de recalls/campanhas por marca, modelo e ano."""

    name = "NHTSA Recalls (Gratuita)"
    reliability = "alta"

    def collect(self, kind: str, identifier: str, specs: dict = None):
        specs = specs or {}
        make = specs.get("make", "")
        model = specs.get("model", "")
        year = specs.get("year", "")

        if kind != "VIN" or not make or not model or not year or make in ("N/D", "Desconhecida"):
            return {"specs": {}, "events": []}

        cache_key = f"nhtsa_recalls:{make}:{model}:{year}"
        cached = get_cached_response(cache_key, max_age_hours=72)
        if cached:
            return cached

        url = (
            f"https://api.nhtsa.gov/recalls/recallsByVehicle"
            f"?make={requests.utils.quote(make)}&model={requests.utils.quote(model)}&modelYear={requests.utils.quote(str(year))}"
        )
        try:
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
            results = resp.json().get("results", []) or []

            events = []
            for item in results[:10]:
                rep_date = (item.get("ReportReceivedDate") or datetime.now().strftime("%Y-%m-%d"))[:10]
                component = (item.get("Component") or "Componente").strip()
                summary = (item.get("Summary") or "").strip().replace("\n", " ")[:110]
                events.append(
                    {
                        "date": rep_date,
                        "type": "Recall / Campanha",
                        "mileage": None,
                        "source": self.name,
                        "reliability": self.reliability,
                        "details": f"[{component}] {summary}",
                    }
                )

            if not events:
                events.append(
                    {
                        "date": datetime.now().strftime("%Y-%m-%d"),
                        "type": "Recalls",
                        "mileage": None,
                        "source": self.name,
                        "reliability": self.reliability,
                        "details": f"Sem recalls registados na base consultada para {make} {model} ({year}).",
                    }
                )

            payload = {"specs": {}, "events": events}
            set_cached_response(cache_key, payload)
            return payload
        except Exception as e:
            return {
                "specs": {},
                "events": [
                    {
                        "date": datetime.now().strftime("%Y-%m-%d"),
                        "type": "Aviso Fonte",
                        "mileage": None,
                        "source": self.name,
                        "reliability": "baixa",
                        "details": f"Consulta de recalls indisponivel: {e}",
                    }
                ],
            }


def run_all_connectors(kind: str, identifier: str):
    merged_specs = {
        "make": "A verificar (sem API gratuita p/ matricula)" if kind == "PLATE" else "Desconhecida",
        "model": identifier if kind == "PLATE" else "Desconhecido",
        "year": "N/D",
        "engine": "N/D",
        "country": "PT / UE" if kind == "PLATE" else "N/D",
    }
    all_events = []

    vin_conn = NhtsaVinConnector()
    vin_res = vin_conn.collect(kind, identifier)
    for k, v in vin_res.get("specs", {}).items():
        if v and v not in ("N/D", "Desconhecida", "Desconhecido"):
            merged_specs[k] = v
    all_events.extend(vin_res.get("events", []))

    recalls_conn = NhtsaRecallsConnector()
    recalls_res = recalls_conn.collect(kind, identifier, specs=merged_specs)
    all_events.extend(recalls_res.get("events", []))

    if kind == "PLATE":
        all_events.append(
            {
                "date": datetime.now().strftime("%Y-%m-%d"),
                "type": "Limitacao Gratuita",
                "mileage": None,
                "source": "Motor Gratuito",
                "reliability": "alta",
                "details": "Nao existe API publica gratuita de historico por matricula; envia VIN ou documentos para cruzar.",
            }
        )

    return merged_specs, all_events
