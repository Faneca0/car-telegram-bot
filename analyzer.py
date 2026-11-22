cat <<'EOF' > analyzer.py
import base64
import json
import os
import re
from datetime import datetime
import requests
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
                    "event_date": raw_date,
                    "type": "Registo PDF",
                    "mileage": km_val,
                    "details": re.sub(r"\s+", " ", line).strip()[:120],
                }
            )

    return extracted_events, full_text


def _parse_iso_date(d_str: str):
    if not d_str:
        return None
    try:
        return datetime.strptime(str(d_str)[:10], "%Y-%m-%d")
    except Exception:
        return None


def analyze_full(events):
    alerts = []
    questions = []
    risk_score = 0

    km_records = []
    dated_records = []

    for ev in events:
        date_val = ev.get("event_date") or ev.get("date") or ""
        dt = _parse_iso_date(date_val)
        if dt:
            dated_records.append((dt, date_val, ev))
        if ev.get("mileage") is not None:
            km_records.append((dt, ev["mileage"], date_val, ev.get("source", "")))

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
        prev_dt, prev_d_str, _ = dated_records[i - 1]
        curr_dt, curr_d_str, _ = dated_records[i]
        gap_days = (curr_dt - prev_dt).days
        if gap_days > 730:
            risk_score += 20
            alerts.append(
                f"LACUNA TEMPORAL: {gap_days} dias sem registos entre {prev_d_str} e {curr_d_str}."
            )
            questions.append(
                f"Que aconteceu ao veiculo entre {prev_d_str} e {curr_d_str}? Pode mostrar faturas ou historico desse periodo?"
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


def _call_gemini(parts: list, max_tokens: int = 1100):
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return None

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.25, "maxOutputTokens": max_tokens},
    }
    try:
        resp = requests.post(url, json=body, timeout=25)
        resp.raise_for_status()
        candidates = resp.json().get("candidates") or []
        out_parts = (((candidates[0] or {}).get("content") or {}).get("parts")) or []
        text = "\n".join((p.get("text") or "").strip() for p in out_parts if p.get("text")).strip()
        return text or None
    except Exception:
        return None


def generate_gemini_vehicle_brief(identifier: str, specs: dict, events: list, alerts: list, extra_context: str = ""):
    payload_data = {
        "identifier": identifier,
        "specs": specs,
        "events": events[:15],
        "alerts": alerts[:10],
        "extra_context": (extra_context or "")[:3000],
    }

    prompt = (
        "És um especialista técnico automóvel pragmático em Portugal e na Europa. "
        "Com base nos dados abaixo, responde em português de Portugal de forma clara, direta e útil:\n"
        "1. **Resumo / Transcrição**: resume os dados identificados, eventos, documentos ou anúncios.\n"
        "2. **Pontos cruciais a vigiar**: lista os problemas crónicos ou pontos sensíveis típicos do veículo/motorização/faixa etária "
        "(mecânica, eletrónica, desgaste, importação ou coerência de KM). Se ainda só houver matrícula/faixa de ano, "
        "indica o que vigiar nessa faixa e o que pedir para afinar.\n"
        "3. **O que exigir / testar já**: verificações práticas antes de avançar (IPO, faturas, leitura de centralina, prova de KM).\n\n"
        f"DADOS:\n{json.dumps(payload_data, ensure_ascii=False)}"
    )
    return _call_gemini([{"text": prompt}], max_tokens=1100)


def transcribe_and_summarize_text(raw_text: str, mode: str = "documento/anúncio"):
    prompt = (
        f"Transcreve e resume de forma estruturada este conteúdo ({mode}) relacionado com um veículo em português de Portugal:\n"
        "- **Dados extraídos** (matrícula, VIN, marca/modelo/ano, motor, datas, quilómetros, valores, oficinas/IPO)\n"
        "- **Resumo executivo**\n"
        "- **Alertas / Pontos a confirmar**\n\n"
        f"CONTEÚDO:\n{(raw_text or '')[:6000]}"
    )
    return _call_gemini([{"text": prompt}], max_tokens=1000)


def transcribe_and_summarize_image(image_bytes: bytes, mime_type: str = "image/jpeg", caption: str = ""):
    b64_data = base64.b64encode(image_bytes).decode("utf-8")
    prompt = (
        "Analisa esta imagem automóvel (documento, inspeção, fatura, quadrante, matrícula ou anúncio) em português de Portugal.\n"
        "1. **Transcrição fiel** do texto/números visíveis relevantes (datas, km, matrícula, VIN, peças/serviços).\n"
        "2. **Resumo estruturado** do que mostra.\n"
        "3. **Pontos cruciais / O que verificar** com base no que se vê.\n"
        f"Contexto adicional do utilizador: {caption or 'Nenhum'}"
    )
    return _call_gemini(
        [
            {"text": prompt},
            {"inline_data": {"mime_type": mime_type, "data": b64_data}},
        ],
        max_tokens=1100,
    )
EOF
