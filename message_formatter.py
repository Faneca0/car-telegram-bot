def build_chat_report_messages(
    identifier: str,
    vehicle: dict,
    events: list,
    alerts: list,
    questions: list,
    risk_level: str,
    max_len: int = 3800,
):
    lines = [
        f"<b>RELATORIO DE HISTORICO: {identifier}</b>",
        f"<b>Risco:</b> {risk_level}",
        "",
        "<b>1. Identificacao e Dados Tecnicos</b>",
        f"• <b>Veiculo:</b> {vehicle.get('make', 'N/D')} {vehicle.get('model', 'N/D')}",
        f"• <b>Ano:</b> {vehicle.get('year', 'N/D')}",
        f"• <b>Motorizacao:</b> {vehicle.get('engine', 'N/D')}",
        f"• <b>Origem / Regiao:</b> {vehicle.get('country', 'N/D')}",
        "",
        "<b>2. Analise e Alertas</b>",
    ]

    for alert in alerts:
        lines.append(f"• {alert}")

    lines.append("")
    lines.append("<b>3. Registos Conhecidos (Cronologico)</b>")
    if not events:
        lines.append("• Sem eventos registados ate ao momento.")
    else:
        for ev in events[-15:]:
            km_part = f" | {ev['mileage']:,} km" if ev.get("mileage") is not None else ""
            src_part = f" [{ev.get('source', 'N/D')}]"
            dt_part = ev.get("event_date", "Data N/D")
            det_part = ev.get("details", "")
            lines.append(f"• <code>{dt_part}</code>{km_part}{src_part}: {det_part}")

    lines.append("")
    lines.append("<b>4. Perguntas para o Vendedor</b>")
    for idx, q in enumerate(questions, 1):
        lines.append(f"{idx}. {q}")

    full_text = "\n".join(lines)
    if len(full_text) <= max_len:
        return [full_text]

    chunks = []
    current = ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > max_len:
            if current:
                chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks
