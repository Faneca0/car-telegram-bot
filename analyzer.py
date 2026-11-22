import re
from datetime import datetime
from pypdf import PdfReader


def parse_pdf_document(file_path: str):
    reader = PdfReader(file_path)
    full_text = "\n".join((page.extract_text() or "") for page in reader.pages)

    extracted_events = []
    date_pattern = re.compile(r"(\d{4}-\d{2}-\d{2}|\d{2}[-/]\d{2}[-/]\d{4})")
    km_pattern = re.compile(
        r"(\d{1,3}(?:[.\s]\d{3})+|\d{4,6})\s*(?:km|kms|quilómetros|quilometros)", re.IGNORECASE
    )

    for line in full_text.splitlines():
        d_match = date_pattern.search(line)
        k_match = km_pattern.search(line)
        if d_match or k_match:
            raw_date = d_match.group(1) if d_match else "Data N/D"
            if re.match(r"\d{2}[-/]\d{2}[-/]\d{4}", raw_date):
                parts = re.split(r"[-/]", raw_date)
                raw_date = f"{parts[2]}-{parts[1]}-{parts[0]}"

            km_val = None
            if k_match:
                km_val = int(re.sub(r"[.\s]", "", k_match.group(1)))

            extracted_events.append(
                {
                    "date": raw_date,
                    "type": "Registo PDF",
                    "mileage": km_val,
                    "details": re.sub(r"\s+", " ", line).strip()[:120],
                }
            )

    return extracted_events


def _parse_iso_date(d_str: str):
    try:
        return datetime.strptime(d_str[:10], "%Y-%m-%d")
    except Exception:
        return None


def analyze_full(events):
    alerts = []
    questions = []
    risk_score = 0

    km_records = []
    dated_records = []

    for ev in events:
        dt = _parse_iso_date(ev.get("event_date", ""))
        if dt:
            dated_records.append((dt, ev))
        if ev.get("mileage") is not None:
            km_records.append((dt, ev["mileage"], ev.get("event_date", ""), ev.get("source", "")))

    valid_km = [x for x in km_records if x[0] is not None]
    valid_km.sort(key=lambda x: x[0])

    for i in range(1, len(valid_km)):
        prev_dt, prev_km, prev_d_str, _ = valid_km[i - 1]
        curr_dt, curr_km, curr_d_str, _ = valid_km[i]

        if curr_km < prev_km:
            diff = prev_km - curr_km
            risk_score += 50
            alerts.append(
                f"ALERTA CRITICO: Recuo de {diff:,} km ({prev_km:,} km em {prev_d_str} -> {curr_km:,} km em {curr_d_str})."
            )
            questions.append(
                f"Porque consta {prev_km:,} km em {prev_d_str} e {curr_km:,} km em {curr_d_str}? Existe troca de quadrante ou erro de registo?"
            )
        else:
            years = max((curr_dt - prev_dt).days / 365.25, 0.25)
            annual_km = (curr_km - prev_km) / years
            if years >= 1.5 and annual_km < 2500:
                risk_score += 15
                alerts.append(
                    f"AVISO QUILOMETRAGEM: Media baixa de ~{int(annual_km):,} km/ano entre {prev_d_str} e {curr_d_str}."
                )
                questions.append(
                    f"O veiculo esteve parado ou com pouco uso entre {prev_d_str} e {curr_d_str}? Ha comprovativos disso?"
                )

    dated_records.sort(key=lambda x: x[0])
    for i in range(1, len(dated_records)):
        prev_dt, prev_ev = dated_records[i - 1]
        curr_dt, curr_ev = dated_records[i]
        gap_days = (curr_dt - prev_dt).days
        if gap_days > 730:
            risk_score += 20
            alerts.append(
                f"LACUNA TEMPORAL: {gap_days} dias sem registos entre {prev_ev['event_date']} e {curr_ev['event_date']}."
            )
            questions.append(
                f"Que aconteceu ao veiculo entre {prev_ev['event_date']} e {curr_ev['event_date']}? Pode mostrar faturas ou historico desse periodo?"
            )

    if len(km_records) < 2:
        risk_score += 10
        alerts.append(
            "COBERTURA LIMITADA: Ha menos de 2 registos de quilometragem verificados no historico atual."
        )
        questions.append(
            "Tem o historico completo de inspecoes (IPO) e revisoes com datas e quilometragens reais?"
        )

    if not alerts:
        alerts.append("SEM ANOMALIAS CRITICAS: Nenhuma inconsistencia detetada nos dados recolhidos ate ao momento.")

    if not questions:
        questions.extend(
            [
                "Existe livro de revisoes carimbado ou faturas detalhadas de manutencao?",
                "O veiculo sofreu algum acidente, repintura ou importacao anterior?",
                "Posso verificar o numero de chassis (VIN) diretamente no chassi e nos documentos?",
            ]
        )

    if risk_score >= 50:
        risk_level = "ALTO"
    elif risk_score >= 20:
        risk_level = "MEDIO"
    else:
        risk_level = "BAIXO"

    return alerts, questions[:5], risk_level
    
    import json
import os
import requests


def generate_gemini_vehicle_brief(identifier: str, specs: dict, events: list, alerts: list, extra_context: str = ""):
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return None

    payload_data = {
        "identifier": identifier,
        "specs": specs,
        "events": events[:15],
        "alerts": alerts[:10],
        "extra_context": (extra_context or "")[:2500],
    }

    prompt = (
        "És um especialista técnico automóvel pragmático em Portugal e na Europa. "
        "Com base nos dados abaixo (mesmo quando a matrícula ou VIN tiver dados parciais), responde em português de Portugal, "
        "de forma direta, estruturada e útil para alguém que quer avaliar o veículo e não perder dinheiro:\n"
        "1. **Resumo / Transcrição**: resume o que está identificado ou transcrito até agora.\n"
        "2. **Pontos cruciais a vigiar**: se a marca/modelo/motor/ano ou tipo de carro estiver identificado (ou inferido), lista os "
        "problemas crónicos/frequentes típicos dessa família/motorização/época (mecânica, eletrónica, desgaste, importação/KM); "
        "se ainda só houver matrícula/faixa de ano, indica o que vigiar nessa faixa etária e pede marca/modelo/motor ou documento/foto para afinar.\n"
        "3. **O que exigir / testar já**: 3 a 4 verificações concretas (IPO, faturas, diagnóstico, prova de KM).\n\n"
        f"DADOS:\n{json.dumps(payload_data, ensure_ascii=False)}"
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 900},
    }

    try:
        resp = requests.post(url, json=body, timeout=20)
        resp.raise_for_status()
        candidates = resp.json().get("candidates") or []
        parts = (((candidates[0] or {}).get("content") or {}).get("parts")) or []
        text = "\n".join((p.get("text") or "").strip() for p in parts if p.get("text")).strip()
        return text or None
    except Exception:
        return None

