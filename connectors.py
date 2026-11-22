import re
from datetime import datetime
import requests
from database import get_cached_response, set_cached_response


WMI_PREFIXES = {
    "WBA": ("BMW", "Alemanha"),
    "WBS": ("BMW M", "Alemanha"),
    "WBY": ("BMW i", "Alemanha"),
    "WDB": ("Mercedes-Benz", "Alemanha"),
    "W1K": ("Mercedes-Benz", "Alemanha"),
    "W1N": ("Mercedes-Benz", "Alemanha"),
    "WAU": ("Audi", "Alemanha"),
    "WVW": ("Volkswagen", "Alemanha"),
    "WV1": ("Volkswagen Veículos Comerciais", "Alemanha"),
    "WV2": ("Volkswagen Veículos Comerciais", "Alemanha"),
    "WP0": ("Porsche", "Alemanha"),
    "VF1": ("Renault", "França"),
    "VF3": ("Peugeot", "França"),
    "VF7": ("Citroën", "França"),
    "ZFA": ("Fiat", "Itália"),
    "ZAR": ("Alfa Romeo", "Itália"),
    "VSS": ("SEAT", "Espanha"),
    "VSK": ("Nissan", "Espanha / Europa"),
    "TMB": ("Škoda", "Chéquia"),
    "YV1": ("Volvo", "Suécia"),
    "YS3": ("Saab", "Suécia"),
    "JHM": ("Honda", "Japão"),
    "JT": ("Toyota", "Japão"),
    "JN1": ("Nissan", "Japão"),
    "JMZ": ("Mazda", "Japão"),
    "KMH": ("Hyundai", "Coreia do Sul"),
    "KNA": ("Kia", "Coreia do Sul"),
    "1HG": ("Honda", "EUA"),
    "1FA": ("Ford", "EUA"),
    "1G1": ("Chevrolet", "EUA"),
    "5YJ": ("Tesla", "EUA"),
    "LR": ("Land Rover", "Reino Unido"),
    "SAL": ("Land Rover", "Reino Unido"),
}


def detect_pt_plate_format(plate: str):
    clean = re.sub(r"[^A-Z0-9]", "", (plate or "").upper())
    if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z]{2}", clean):
        return ("AA-00-AA", "Março 2020 – Atualidade (série atual PT)", "baixa")
    if re.fullmatch(r"\d{2}[A-Z]{2}\d{2}", clean):
        return ("00-AA-00", "2005 – início de 2020 (aprox.)", "media")
    if re.fullmatch(r"\d{2}\d{2}[A-Z]{2}", clean):
        return ("00-00-AA", "1992 – 2005 (aprox.)", "media")
    if re.fullmatch(r"[A-Z]{2}\d{2}\d{2}", clean):
        return ("AA-00-00", "1987 – 1992 (aprox.)", "alta")
    return ("Formato PT não padrão / estrangeiro", "Data/origem a confirmar", "media")


def decode_wmi(vin: str):
    clean = re.sub(r"[^A-Z0-9]", "", (vin or "").upper())
    if len(clean) < 3:
        return None
    if clean[:3] in WMI_PREFIXES:
        return WMI_PREFIXES[clean[:3]]
    if clean[:2] in WMI_PREFIXES:
        return WMI_PREFIXES[clean[:2]]
    return None


class BaseConnector:
    name = "Base"
    reliability = "media"

    def collect(self, kind: str, identifier: str):
        return {"specs": {}, "events": []}


class PtPlateConnector(BaseConnector):
    name = "Heurística Matrícula PT"
    reliability = "media"

    def collect(self, kind: str, identifier: str):
        if kind != "PLATE":
            return {"specs": {}, "events": []}

        fmt, period, risk_hint = detect_pt_plate_format(identifier)
        today = datetime.now().strftime("%Y-%m-%d")
        return {
            "specs": {
                "plate_format": fmt,
                "estimated_period": period,
                "country": "Portugal (PT)",
            },
            "events": [
                {
                    "date": today,
                    "type": "Formato Matrícula PT",
                    "mileage": None,
                    "source": self.name,
                    "reliability": self.reliability,
                    "details": f"Formato {fmt} -> faixa estimada: {period}. Confirmar se o ano real/importação é coerente com a matrícula.",
                }
            ],
        }


class VinWmiConnector(BaseConnector):
    name = "Decodificador WMI (VIN)"
    reliability = "alta"

    def collect(self, kind: str, identifier: str):
        if kind != "VIN":
            return {"specs": {}, "events": []}

        info = decode_wmi(identifier)
        if not info:
            return {"specs": {}, "events": []}

        make, origin = info
        today = datetime.now().strftime("%Y-%m-%d")
        return {
            "specs": {"make": make, "country": origin},
            "events": [
                {
                    "date": today,
                    "type": "Identificação WMI",
                    "mileage": None,
                    "source": self.name,
                    "reliability": self.reliability,
                    "details": f"Prefixo VIN aponta para fabricante: {make} | Origem/região: {origin}.",
                }
            ],
        }


class NhtsaVinConnector(BaseConnector):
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
                "make": (data.get("Make") or "").strip() or "N/D",
                "model": (data.get("Model") or "").strip() or "N/D",
                "year": (data.get("ModelYear") or "").strip() or "N/D",
                "engine": " ".join(engine_parts) or "N/D",
                "country": (data.get("PlantCountry") or "").strip() or "N/D",
                "body": (data.get("BodyClass") or "").strip() or "N/D",
            }
            events = []
            summary_bits = [x for x in [specs["make"], specs["model"], specs["year"], specs["engine"]] if x and x != "N/D"]
            if summary_bits:
                events.append(
                    {
                        "date": datetime.now().strftime("%Y-%m-%d"),
                        "type": "Especificação VIN",
                        "mileage": None,
                        "source": self.name,
                        "reliability": self.reliability,
                        "details": " | ".join(summary_bits) + (f" | {specs['body']}" if specs.get("body") not in (None, "", "N/D") else ""),
                    }
                )

            result = {"specs": specs, "events": events}
            set_cached_response(cache_key, result)
            return result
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
                        "details": f"Consulta NHTSA indisponível: {e}",
                    }
                ],
            }


class NhtsaRecallsConnector(BaseConnector):
    name = "NHTSA Recalls (Gratuita)"
    reliability = "alta"

    def collect(self, kind: str, identifier: str, specs: dict = None):
        specs = specs or {}
        make = specs.get("make", "")
        model = specs.get("model", "")
        year = specs.get("year", "")

        if kind != "VIN" or not make or not model or not year or make in ("N/D", "Desconhecida", "A verificar"):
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
            for item in results[:8]:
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

            payload = {"specs": {}, "events": events}
            set_cached_response(cache_key, payload)
            return payload
        except Exception:
            return {"specs": {}, "events": []}


def run_all_connectors(kind: str, identifier: str):
    merged_specs = {
        "make": "A confirmar",
        "model": identifier if kind == "PLATE" else "A confirmar",
        "year": "N/D",
        "engine": "N/D",
        "country": "Portugal (PT)" if kind == "PLATE" else "N/D",
    }
    all_events = []

    connectors = [
        PtPlateConnector(),
        VinWmiConnector(),
        NhtsaVinConnector(),
    ]

    for conn in connectors:
        res = conn.collect(kind, identifier)
        for k, v in res.get("specs", {}).items():
            if v and v not in ("N/D", "Desconhecida", "Desconhecido", "A confirmar"):
                merged_specs[k] = v
        all_events.extend(res.get("events", []))

    recalls_res = NhtsaRecallsConnector().collect(kind, identifier, specs=merged_specs)
    all_events.extend(recalls_res.get("events", []))

    return merged_specs, all_events
