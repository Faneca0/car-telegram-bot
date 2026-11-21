from datetime import datetime
from fpdf import FPDF


def _latin(text: str) -> str:
    return str(text).encode("latin-1", "replace").decode("latin-1")


class VehicleReportPDF(FPDF):
    def header(self):
        self.set_fill_color(20, 30, 48)
        self.rect(0, 0, 210, 28, "F")
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 15)
        self.cell(0, 11, "RELATORIO DE HISTORICO AUTOMOVEL", new_x="LMARGIN", new_y="NEXT")
        self.set_font("Helvetica", "", 9)
        self.cell(
            0,
            5,
            _latin(f"Gerado em {datetime.now().strftime('%d/%m/%Y %H:%M')} | Ferramenta Pessoal"),
            new_x="LMARGIN",
            new_y="NEXT",
        )
        self.ln(10)

    def footer(self):
        self.set_y(-15)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(128, 128, 128)
        self.cell(0, 10, f"Pagina {self.page_no()}", align="C")


def generate_pdf_report(vehicle, events, alerts, questions, risk_level, output_path):
    pdf = VehicleReportPDF()
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=15)

    # 1. Identificacao
    pdf.set_text_color(20, 30, 48)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, _latin(f"1. Identificacao do Veiculo ({vehicle['vin']})"), new_x="LMARGIN", new_y="NEXT")
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(3)

    rows = [
        ("Marca / Modelo:", f"{vehicle['make']} {vehicle['model']}"),
        ("Ano:", str(vehicle["year"])),
        ("Motorizacao:", str(vehicle["engine"])),
        ("Origem / Regiao:", str(vehicle["country"])),
        ("Nivel de Risco:", risk_level),
    ]
    for label, val in rows:
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(42, 6.5, _latin(label))
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(0, 6.5, _latin(val), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(4)

    # 2. Alertas
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "2. Analise de Risco e Quilometragem", new_x="LMARGIN", new_y="NEXT")
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(3)

    for alert in alerts:
        is_crit = "CRITICO" in alert.upper()
        pdf.set_fill_color(255, 232, 232) if is_crit else pdf.set_fill_color(236, 244, 252)
        pdf.set_text_color(175, 0, 0) if is_crit else pdf.set_text_color(20, 30, 48)
        pdf.set_font("Helvetica", "B", 9)
        pdf.multi_cell(0, 5.5, _latin(alert), fill=True)
        pdf.ln(2)

    pdf.ln(3)

    # 3. Timeline
    pdf.set_text_color(20, 30, 48)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "3. Registos e Historico Cronologico", new_x="LMARGIN", new_y="NEXT")
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(3)

    if not events:
        pdf.set_font("Helvetica", "I", 9)
        pdf.cell(0, 7, "Sem eventos registados.", new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.set_fill_color(230, 235, 240)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(25, 7, "Data", border=1, fill=True)
        pdf.cell(26, 7, "Km", border=1, fill=True)
        pdf.cell(35, 7, "Fonte", border=1, fill=True)
        pdf.cell(104, 7, "Detalhes", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")

        pdf.set_font("Helvetica", "", 8)
        for ev in events:
            km_str = f"{ev['mileage']:,} km" if ev.get("mileage") is not None else "-"
            pdf.cell(25, 6.5, _latin(str(ev.get("event_date", ""))[:12]), border=1)
            pdf.cell(26, 6.5, _latin(km_str), border=1)
            pdf.cell(35, 6.5, _latin(str(ev.get("source", ""))[:18]), border=1)
            pdf.cell(104, 6.5, _latin(str(ev.get("details", ""))[:62]), border=1, new_x="LMARGIN", new_y="NEXT")

    pdf.ln(5)

    # 4. Perguntas para o Vendedor
    pdf.set_text_color(20, 30, 48)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "4. Perguntas Recomendadas para o Vendedor", new_x="LMARGIN", new_y="NEXT")
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(3)

    pdf.set_font("Helvetica", "", 9.5)
    for idx, q in enumerate(questions, 1):
        pdf.multi_cell(0, 5.5, _latin(f"{idx}. {q}"))
        pdf.ln(1.5)

    pdf.output(output_path)
