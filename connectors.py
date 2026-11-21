import os
import requests
from datetime import datetime
from database import get_cached_response, set_cached_response

class BaseConnector:
    name = "Base"
    reliability = "media"

    def collect(self, kind: str, identifier: str):
        """Retorna dict: {'specs': {...}, 'events': [...]}"""
        return {"specs": {}, "events": []}

class NhtsaVinConnector(BaseConnector):
    name = "NHTSA VIN API"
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
            specs = {
                "make": data.get("Make") or "Desconhecida",
                "model": data.get("Model") or "Desconhecido",
                "year": data.get("ModelYear") or "N/D",
                "engine": f"{data.get('DisplacementL', '')}L {data.get('FuelTypePrimary', '')}".strip() or "N/D",
                "country": data.get("PlantCountry") or "N/D",
                "body": data.get("BodyClass") or "N/D",
            }
            result = {
                "specs": specs,
                "events": [{
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "type": "Especificacao VIN",
                    "mileage": None,
                    "source": self.name,
                    "reliability": self.reliability,
                    "details": f"{specs['make']} {specs['model']} ({specs['year']}) - {specs['engine']}"
                }]
            }
            set_cached_response(cache_key, result)
            return result
        except Exception as e:
            return {
                "specs": {"make": "N/D", "model": "N/D", "year": "N/D", "engine": "N/D", "country": "N/D"},
                "events": [{
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "type": "Aviso Fonte",
                    "mileage": None,
                    "source": self.name,
                    "reliability": "baixa",
                    "details": f"Falha na consulta VIN: {e}"
                }]
            }

class CustomExternalApiConnector(BaseConnector):
    """
    Exemplo de conector configuravel por variavel de ambiente (EXTERNAL_VEHICLE_API_URL).
    Permite ligar qualquer endpoint JSON proprio ou de terceiros com cache automatico.
    """
    name = "API Externa Configurada"
    reliability = "alta"

    def collect(self, kind: str, identifier: str):
        api_url = os.getenv("EXTERNAL_VEHICLE_API_URL", "").strip()
        api_key = os.getenv("EXTERNAL_VEHICLE_API_KEY", "").strip()
        if not api_url:
            return {"specs": {}, "events": []}

        cache_key = f"ext_api:{kind}:{identifier}"
        cached = get_cached_response(cache_key, max_age_hours=24)
        if cached:
            return cached

        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        try:
            resp = requests.get(api_url, params={"type": kind, "id": identifier}, headers=headers, timeout=12)
            resp.raise_for_status()
            payload = resp.json()
            result = {
                "specs": payload.get("specs", {}),
                "events": payload.get("events", [])
            }
            set_cached_response(cache_key, result)
            return result
        except Exception as e:
            return {
                "specs": {},
                "events": [{
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "type": "Aviso Fonte",
                    "mileage": None,
                    "source": self.name,
                    "reliability": "baixa",
                    "details": f"Erro na API externa: {e}"
                }]
            }

def run_all_connectors(kind: str, identifier: str):
    connectors = [NhtsaVinConnector(), CustomExternalApiConnector()]
    merged_specs = {
        "make": "A verificar" if kind == "PLATE" else "Desconhecida",
        "model": identifier if kind == "PLATE" else "Desconhecido",
        "year": "N/D",
        "engine": "N/D",
        "country": "PT / UE" if kind == "PLATE" else "N/D",
    }
    all_events = []

    for conn in connectors:
        res = conn.collect(kind, identifier)
        for k, v in res.get("specs", {}).items():
            if v and v not in ("N/D", "Desconhecida", "Desconhecido", "A verificar"):
                merged_specs[k] = v
        all_events.extend(res.get("events", []))

    return merged_specs, all_events
