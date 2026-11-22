cat <<'EOF' > connectors.py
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

TRANSLITERATION = {
    "A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6, "G": 7, "H": 8,
    "J": 1, "K": 2, "L": 3, "M": 4, "N": 5, "P": 7, "R": 9,
    "S": 2, "T": 3, "U": 4, "V": 5, "W": 6, "X": 7, "Y": 8, "Z": 9,
}
VIN_WEIGHTS = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2]


def validate_vin_structure(vin: str):
    clean = re.sub(r"[^A-Z0-9]", "", (vin or "").upper())
    if len(clean) != 17:
        return {"valid_length": False, "forbidden_chars": False, "check_digit_match": None}

    forbidden = bool(re.search(r"[IOQ]", clean))
    total = 0
    for idx, ch in enumerate(clean):
        if ch.isdigit():
            val = int(ch)
        elif ch in TRANSLITERATION:
            val = TRANSLITERATION[ch]
        else:
            return {"valid_length": True, "forbidden_chars": True, "check_digit_match": None}
        total += val * VIN_WEIGHTS[idx]

    rem = total % 11
    expected = "X" if rem == 10 else str(rem)
    return {
        "valid_length": True,
        "forbidden_chars": forbidden,
        "check_digit_match": (clean[8] == expected),
        "expected_check_digit": expected,
    }


def detect_pt_plate_format(plate: str):
    clean = re.sub(r"[^A-Z0-9]", "", (plate or "").upper())
    if re.fullmatch(r"[A-Z]{2}\d{2}[A-Z]{2}", clean):
        return ("AA-00-AA", "Março 2020 – Atualidade (série atual PT)")
    if re.fullmatch(r"\d{2}[A-Z]{2}\d{2}", clean):
        return ("00-AA-00", "2005 – início de 2020 (aprox.)")
    if re.fullmatch(r"\d{2}\d{2}[A-Z]{2}", clean):
        return ("00-00-AA", "1992 – 2005 (aprox.)")
    if re.fullmatch(r"[A-Z]{2}\d{2}\d{2}", clean):
        return ("AA-00-00", "1987 – 1992 (aprox.)")
    return ("Formato PT não padrão / estrangeiro", "Data/origem a confirmar")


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

        fmt, period = detect_pt_plate_format(identifier)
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
                    "event_date": today,
                    "type": "Formato Matrícula PT",
                    "mileage": None,
                    "source": self.name,
                    "reliability": self.reliability,
                    "details": f"Formato {fmt} -> faixa estimada: {period}. Confirmar coerência com ano real e eventual importação.",
                }
            ],
        }


class VinWmiConnector(BaseConnector):
    name = "Decodificador WMI & Estrutura VIN"
    reliability = "alta"

    def collect(self, kind: str, identifier: str):
        if kind != "VIN":
            return {"specs": {}, "events": []}

        today = datetime.now().strftime("%Y-%m-%d")
        specs = {}
        events = []

        wmi = decode_wmi(identifier)
        if wmi:
            make, origin = wmi
            specs["make"] = make
            specs["country"] = origin
            events.append(
                {
                    "date": today,
                    "event_date": today,
                    "type": "Identificação WMI",
                    "mileage": None,
                    "source": self.name,
                    "reliability": self.reliability,
                    "details": f"Prefixo VIN aponta para fabricante: {make} | Origem/região: {origin}.",
                }
            )

        vin_check = validate_vin_structure(identifier)
        if vin_check.get("forbidden_chars"):
            events.append(
                {
                    "date": today,
                    "event_date": today,
                    "type": "Alerta Estrutura VIN",
                    "mileage": None,
                    "source": self.name,
                    "reliability": "alta",
                    "details": "VIN contém caracteres I, O ou Q (inválidos na norma ISO 3779) — verificar erro de leitura/OCR ou digitação.",
                }
            )
        elif vin_check.get("check_digit_match") is False:
            events.append(
                {
                    "date": today,
                    "event_date": today,
                    "type": "Aviso Dígito Controlo VIN",
                    "mileage": None,
                    "source": self.name,
                    "reliability": "media",
                    "details": f"9.º dígito do VIN não bate com o check-digit ISO (esperado '{vin_check.get('expected_check_digit')}'); comum em VINs europeus sem check-digit padrão, mas convém confirmar no chassi.",
                }
            )

        return {"specs": specs, "events": events}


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
                today = datetime.now().strftime("%Y-%m-%d")
                events.append(
                    {
                        "date": today,
                        "event_date": today,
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
            today = datetime.now().strftime("%Y-%m-%d")
            return {
                "specs": {},
                "events": [
                    {
                        "date": today,
                        "event_date": today,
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

        if kind != "VIN" or not make or not model or not year or make in ("N/D", "Desconhecida", "A confirmar"):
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
                        "event_date": rep_date,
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

    for conn in [PtPlateConnector(), VinWmiConnector(), NhtsaVinConnector()]:
        res = conn.collect(kind, identifier)
        for k, v in res.get("specs", {}).items():
            if v and v not in ("N/D", "Desconhecida", "Desconhecido", "A confirmar"):
                merged_specs[k] = v
        all_events.extend(res.get("events", []))

    recalls_res = NhtsaRecallsConnector().collect(kind, identifier, specs=merged_specs)
    all_events.extend(recalls_res.get("events", []))

    return merged_specs, all_events
EOF
