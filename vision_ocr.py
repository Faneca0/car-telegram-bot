import base64
import io
import json
import os
import re
import requests
from PIL import Image, ImageOps

def _prepare_image_b64(image_path: str) -> str:
    img = Image.open(image_path)
    img = ImageOps.exif_transpose(img)
    if img.width > 1280:
        ratio = 1280 / float(img.width)
        img = img.resize((1280, int(img.height * ratio)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("utf-8")

def extract_vehicle_id_vision(image_path: str):
    """
    Usa Gemini API (se GEMINI_API_KEY estiver definida) para ler VIN ou matricula.
    Retorna: (kind, value, confidence, raw_summary)
    """
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None, None, "baixa", "GEMINI_API_KEY nao configurada."

    img_b64 = _prepare_image_b64(image_path)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"

    prompt = (
        "Analisa esta imagem e identifica se contem um VIN (17 caracteres alfanumericos sem I, O, Q) "
        "ou uma matricula de veiculo. Responde APENAS com JSON valido sem markdown:\n"
        '{"kind": "VIN" | "PLATE" | null, "value": "STRING_OU_NULL", "confidence": "alta" | "media" | "baixa", "note": "curto"}'
    )

    payload = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/jpeg", "data": img_b64}}
            ]
        }]
    }

    try:
        resp = requests.post(url, json=payload, timeout=20)
        resp.raise_for_status()
        text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        text = re.sub(r"^```json\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
        data = json.loads(text)

        kind = data.get("kind")
        val = (data.get("value") or "").strip().upper()
        conf = (data.get("confidence") or "media").lower()
        note = data.get("note") or ""

        if kind == "VIN" and re.match(r"^[A-HJ-NPR-Z0-9]{17}$", val):
            return "VIN", val, conf, note

        if kind == "PLATE" and len(re.sub(r"[^A-Z0-9]", "", val)) >= 4:
            clean_plate = re.sub(r"[^A-Z0-9]", "", val)
            if len(clean_plate) == 6:
                clean_plate = f"{clean_plate[0:2]}-{clean_plate[2:4]}-{clean_plate[4:6]}"
            return "PLATE", clean_plate, conf, note

        return None, None, "baixa", note or text[:120]
    except Exception as e:
        return None, None, "baixa", f"Erro Vision OCR: {e}"
