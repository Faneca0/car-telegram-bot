"""Relatórios HTML seguros para o bot de Telegram (sem dependências externas)."""

from collections.abc import Mapping
from datetime import date, datetime
from html import escape
import re
import unicodedata

TELEGRAM_LIMIT = 3800  # margem face ao limite da API e ao send_chunks do bot
MAX_DATED_EVENTS = 15
MAX_UNDATED_EVENTS = 5
MAX_ALERTS = 30
MAX_QUESTIONS = 15
UNKNOWN = "N/D"


def _text(value, limit=1000, default=UNKNOWN):
    """Normaliza texto externo; nunca o interpreta como HTML."""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return default
    value = str(value)
    # Remove controlos, surrogates e controlos de direção que podem falsificar
    # visualmente números/VIN; conserva os caracteres de composição de emoji.
    value = "".join(
        " " if c.isspace() else c
        for c in value
        if unicodedata.category(c) not in {"Cc", "Cs", "Cf"}
        or c.isspace() or c in "\u200c\u200d"
    )
    value = " ".join(value.split())
    if not value:
        return default
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def _units(text):
    return len(text.encode("utf-16-le")) // 2


def _items(value):
    return value if isinstance(value, (list, tuple)) else ()


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    value = value.strip()
    for pattern, fmt in ((r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d"),
                         (r"\d{2}/\d{2}/\d{4}", "%d/%m/%Y"),
                         (r"\d{2}-\d{2}-\d{4}", "%d-%m-%Y")):
        if re.fullmatch(pattern, value):
            try:
                return datetime.strptime(value, fmt).date()
            except ValueError:
                return None
    return None


def _event_date(event):
    a, b = event.get("event_date"), event.get("date")
    first, second = _date(a), _date(b)
    if a and b and first != second:
        return None
    result = first if a else second
    return result if result and result <= date.today() else None


def _mileage(event):
    value = event.get("mileage")
    if value is None:
        return ""
    if isinstance(value, str):
        value = value.strip()
        if re.fullmatch(r"[0-9]{1,7}", value):
            value = int(value)
        elif re.fullmatch(r"[0-9]{1,3}(?:[. ][0-9]{3}){1,2}", value):
            if "." in value and " " in value:
                return "Valor de quilometragem inválido ou ambíguo"
            value = int(re.sub(r"[. ]", "", value))
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 5_000_000:
        return "Valor de quilometragem inválido ou ambíguo"
    unit = _text(event.get("unit", "km"), 30).casefold()
    number = f"{value:,}".replace(",", " ")
    if unit in {"km", "kms", "quilómetros", "quilometros"}:
        shown = f"{number} km"
    elif unit in {"mi", "mile", "miles", "milhas", "milha"}:
        shown = f"{number} milhas (unidade original)"
    else:
        shown = f"{number} (unidade desconhecida)"
    if event.get("identity_conflict"):
        label = "identidade em conflito; não validado"
    elif event.get("mileage_kind", "odometer") != "odometer":
        label = "não classificado como leitura de quadrante"
    elif event.get("verified") is True:
        label = "marcado como verificado na origem"
    else:
        label = "leitura não verificada"
    return f"{shown} — {label}"


def _event_line(event, day):
    when = day.strftime("%d/%m/%Y") if day else "Data ausente, inválida ou por confirmar"
    kind = _text(event.get("event_type") or event.get("type"), 120, "Registo")
    source = _text(event.get("source"), 180)
    page = event.get("page")
    if type(page) is int and page > 0:
        source += f", pág. {page}"
    parts = [when, kind]
    mileage = _mileage(event)
    if mileage:
        parts.append(mileage)
    parts.append(f"Fonte: {source}")
    details = _text(event.get("details"), 1000, "")
    if details:
        parts.append(details)
    return "• " + " | ".join(parts)


def _message(value):
    if isinstance(value, Mapping):
        value = value.get("message") or value.get("text") or value.get("question")
    return _text(value, 1800, "")


def _render_line(text, bold, limit):
    """Divide antes de escapar: nunca corta entidades HTML ou tags."""
    if not text:
        return [""]
    start, end = ("<b>", "</b>") if bold else ("", "")
    budget = limit - _units(start + end)
    # Cada linha é composta apenas por texto escapado e, opcionalmente,
    # uma tag b completa. Conta-se o HTML bruto em UTF-16, de forma conservadora.
    chunks, current, size = [], [], 0
    for char in text:
        atom = escape(char, quote=False)
        length = _units(atom)
        if size + length > budget:
            chunks.append(start + "".join(current) + end)
            current, size = [], 0
        current.append(atom)
        size += length
    if current:
        chunks.append(start + "".join(current) + end)
    return chunks


def _pack(lines, limit):
    chunks, current, size = [], [], 0
    for text, bold in lines:
        for line in _render_line(text, bold, limit):
            length = _units(line)
            if current and size + 1 + length > limit:
                msg = "\n".join(current).strip()
                if msg:
                    chunks.append(msg)
                current, size = [], 0
            if not current and not line:
                continue
            size += length + bool(current)
            current.append(line)
    msg = "\n".join(current).strip()
    if msg:
        chunks.append(msg)
    return chunks


def build_chat_report_messages(
    identifier: str,
    vehicle: dict,
    events: list,
    alerts: list,
    questions: list,
    risk_level: str,
    max_len: int = TELEGRAM_LIMIT,
):
    """Mantém o contrato original: devolve list[str] para parse_mode='HTML'.

    Apresenta o risco recebido, sem o recalcular. A confiança e o risco
    mecânico são apresentados separadamente pelo bot.py atualizado.
    """
    if type(max_len) is not int or max_len < 32:
        raise ValueError("max_len deve ser um inteiro igual ou superior a 32.")
    limit = min(max_len, TELEGRAM_LIMIT)
    vehicle = vehicle if isinstance(vehicle, Mapping) else {}
    lines = []

    def add(text="", bold=False):
        lines.append((text, bold))

    def section(title):
        add()
        add(title, True)

    risk = _text(risk_level, 30, "INDETERMINADO").upper()
    risk = {"ALTO": "ALTO", "MEDIO": "MÉDIO", "MÉDIO": "MÉDIO", "BAIXO": "BAIXO",
            "INDETERMINADO": "INDETERMINADO"}.get(risk, "INDETERMINADO")
    add("RELATÓRIO DE HISTÓRICO AUTOMÓVEL", True)
    add("Identificador: " + _text(identifier, 100))
    add("Risco documental: " + risk, True)
    if risk == "INDETERMINADO":
        add("Os dados disponíveis não permitem uma classificação conclusiva.")
    add("Avaliação documental indicativa. Não certifica autenticidade, ausência de fraude ou estado mecânico.")

    section("1. Identificação e dados técnicos")
    make = _text(vehicle.get("make"), 150, "")
    model = _text(vehicle.get("model"), 150, "")
    add("• Veículo: " + (" ".join(x for x in (make, model) if x) or UNKNOWN))
    for label, key in (("Ano", "year"), ("Motorização", "engine"), ("Origem / região", "country")):
        add(f"• {label}: {_text(vehicle.get(key), 200)}")
    add("Dados disponíveis nas fontes; confirmar no veículo e na documentação.")

    section("2. Análise e alertas")
    alert_lines = list(dict.fromkeys(t for a in _items(alerts) if (t := _message(a))))
    if alert_lines:
        for item in alert_lines[:MAX_ALERTS]:
            add("• " + item)
        if len(alert_lines) > MAX_ALERTS:
            add(f"• {len(alert_lines) - MAX_ALERTS} alertas adicionais não apresentados.")
    else:
        add("• Sem alertas disponibilizados para apresentação. Não equivale a ausência de anomalias.")

    section("3. Registos conhecidos (cronologia)")
    records = [e for e in _items(events) if isinstance(e, Mapping)]
    dated, undated = [], []
    for event in records:
        day = _event_date(event)
        if day:
            dated.append((day, event))
        else:
            undated.append(event)
    dated.sort(key=lambda item: item[0])
    add(f"Total: {len(records)} | Com data utilizável: {len(dated)} | Sem data utilizável: {len(undated)}")
    if not records:
        add("• Sem registos disponíveis até ao momento.")
    if len(dated) > MAX_DATED_EVENTS:
        add(f"A mostrar os {MAX_DATED_EVENTS} registos datados mais recentes; {len(dated) - MAX_DATED_EVENTS} anteriores omitidos desta apresentação.")
    for day, event in dated[-MAX_DATED_EVENTS:]:
        add(_event_line(event, day))
    if undated:
        add("Registos sem data utilizável (fora da cronologia):", True)
        for event in undated[-MAX_UNDATED_EVENTS:]:
            add(_event_line(event, None))
        if len(undated) > MAX_UNDATED_EVENTS:
            add(f"• {len(undated) - MAX_UNDATED_EVENTS} registos sem data não apresentados.")
    if len(records) < len(_items(events)):
        add(f"• {len(_items(events)) - len(records)} entradas inválidas não apresentadas.")

    section("4. Perguntas para o vendedor")
    question_lines = list(dict.fromkeys(t for q in _items(questions) if (t := _message(q))))
    if not question_lines:
        add("• Confirma o VIN, as inspeções e as faturas de manutenção antes da compra.")
    for index, item in enumerate(question_lines[:MAX_QUESTIONS], 1):
        add(f"{index}. {item}")
    if len(question_lines) > MAX_QUESTIONS:
        add(f"• {len(question_lines) - MAX_QUESTIONS} perguntas adicionais não apresentadas.")
    return _pack(lines, limit)
