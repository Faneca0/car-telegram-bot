"""Local export of the existing CarBot report; no queries or persistent files."""
from datetime import date
from io import BytesIO
from pathlib import Path
import re
from xml.sax.saxutils import escape

MAX_REPORT = 150_000


def filename(identifier):
    return 'CarBot_' + (re.sub(r'[^A-Z0-9-]', '', str(identifier).upper())[:32] or 'veiculo') + '.pdf'


def blocks_text(blocks):
    sections = []
    for block in blocks:
        if block['rows']:
            lines = [f"{len(sections) + 1}. {block['title']}"]
            lines.extend(f'{label} · {value}' for label, value in block['rows'])
            if block['note']:
                lines.append(block['note'])
            sections.append('\n'.join(lines))
    return '\n\n'.join(sections) or 'Sem informação disponível para exportar.'


def chart_series(blocks, metric):
    """Keep source groups separate and suppress ambiguous dates."""
    if metric == 'price':
        key = 'price_chart'
        labels = {
            'Anúncios e preços': 'Preços anunciados · Portugal',
            'Registos públicos por VIN': 'Preços anunciados · pesquisa por VIN',
            'Registos pessoais': 'Preços declarados pelo utilizador',
        }
    else:
        key = 'chart'
        labels = {
            'Quilometragem': 'Evolução da quilometragem · leituras da cronologia',
            'Anúncios e preços': 'Quilometragem anunciada · Portugal',
            'Registos pessoais': 'Quilometragem declarada pelo utilizador',
        }
    minimum = 1 if metric == 'price' else 0
    series = []
    for block in blocks:
        chart = block.get(key)
        title = labels.get(block['title'])
        if title and chart and chart[0] == metric:
            points = {(stamp, value) for stamp, value in chart[1]
                      if type(stamp) is date and stamp <= date.today() and type(value) is int and value >= minimum}
            days = {stamp for stamp, _ in points}
            if len(days) >= 2 and len(days) == len(points):
                series.append((title, sorted(points)[-30:]))
    return series


def render_pdf(identifier, report, dashboard=None, *, generated_on=None, photos=(), prices=(), mileage=()):
    if not isinstance(report, str) or not report.strip() or len(report) > MAX_REPORT:
        raise ValueError('Dossiê vazio ou acima do limite de exportação.')
    # Lazy imports: a missing optional PDF dependency never stops the Telegram bot.
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, PageBreak
    from PIL import Image as PILImage
    from reportlab.graphics.shapes import Drawing, Line, Circle, String
    fontdir = Path('/usr/share/fonts/truetype/dejavu')
    for name, file in [('CarBotSans', 'DejaVuSans.ttf'), ('CarBotBold', 'DejaVuSans-Bold.ttf')]:
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(fontdir / file)))
    ink, teal, muted = map(colors.HexColor, ('#172B3D', '#087D70', '#526678'))
    styles = {
        'title': ParagraphStyle('cb_title', fontName='CarBotBold', fontSize=25, leading=31, textColor=ink, spaceAfter=10),
        'heading': ParagraphStyle('cb_heading', fontName='CarBotBold', fontSize=14, leading=19, textColor=teal, spaceBefore=12, spaceAfter=6, keepWithNext=True),
        'body': ParagraphStyle('cb_body', fontName='CarBotSans', fontSize=10, leading=15, textColor=ink, spaceAfter=5, splitLongWords=True),
        'note': ParagraphStyle('cb_note', fontName='CarBotSans', fontSize=9, leading=13, textColor=muted, spaceAfter=8),
    }
    def clean(s):
        return escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', str(s)))
    def para(text, style='body'):
        text = str(text)
        source = re.fullmatch(r'([^<>\n]{1,120}) · (https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9_./?=&%+~-]*)?)', text)
        if source:
            label, url = source.groups()
            return Paragraph(f'<link href="{escape(url)}" color="#087D70">{clean(label)}</link>', styles[style])
        return Paragraph(clean(text), styles[style])
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, leftMargin=42, rightMargin=42, topMargin=62, bottomMargin=52,
                            title='CarBot - Dossiê automóvel', author='CarBot')
    stamp = (generated_on or date.today()).strftime('%d/%m/%Y')
    story = [para('Dossiê automóvel', 'title'), para(str(identifier) + '  |  Dossiê de ' + stamp, 'note'),
             para('Relatório de apoio à decisão. Não certifica o histórico, a identidade nem o estado do veículo. Dados indisponíveis não equivalem à ausência de problemas. Uso pessoal; respeitar as condições das fontes.', 'note')]
    dashboards = dashboard if isinstance(dashboard, (list, tuple)) else [dashboard]
    for page in dashboards[:12]:
        if not page:
            continue
        try:
            stream = BytesIO(page)
            with PILImage.open(stream) as im:
                width, height = im.size
                if im.format != 'PNG' or not 0 < width * height <= 10_000_000:
                    raise ValueError('Imagem inválida')
                im.verify()
            stream.seek(0)
            scale = min(430 / width, 540 / height)
            story.extend([Spacer(1, 5), Image(stream, width=width*scale, height=height*scale), PageBreak()])
        except (OSError, ValueError, TypeError):
            pass  # Export the complete text even when an image cannot be embedded.
    if photos:
        story.append(para('Fotografias da pesquisa pública', 'heading'))
        for picture, caption in photos[:3]:
            thumbnail = picture.copy()
            thumbnail.thumbnail((420, 230))
            stream = BytesIO()
            thumbnail.save(stream, format='PNG')
            stream.seek(0)
            story.extend([Image(stream, width=thumbnail.width, height=thumbnail.height),
                          para(caption + ' · associação indicativa', 'note')])
    charts = [(title, points, 'km') for title, points in mileage]
    charts.extend((title, points, '€') for title, points in prices)
    for title, points, unit in charts:
        story.append(para(title, 'heading'))
        chart = Drawing(470, 142)
        left, right, bottom, top = 76, 452, 25, 124
        low, high = min(value for _, value in points), max(value for _, value in points)
        first, last = points[0][0], points[-1][0]
        chart.add(Line(left, bottom, right, bottom, strokeColor=muted))
        chart.add(Line(left, bottom, left, top, strokeColor=muted))
        for value, y in [(low, bottom), (high, top)] if low != high else [(low, (bottom + top) / 2)]:
            chart.add(String(left - 8, y - 3, f'{value:,} {unit}'.replace(',', ' '),
                             textAnchor='end', fontName='CarBotSans', fontSize=9, fillColor=muted))
        for stamp, x, anchor in ((first, left, 'start'), (last, right, 'end')):
            chart.add(String(x, 8, stamp.strftime('%d/%m/%Y'), textAnchor=anchor,
                             fontName='CarBotSans', fontSize=9, fillColor=muted))
        previous = None
        for stamp, value in points:
            x = left + (right - left) * (stamp - first).days / (last - first).days
            y = bottom + (top - bottom) * ((value - low) / (high - low) if high != low else 0.5)
            if previous:
                chart.add(Line(*previous, x, y, strokeColor=teal, strokeWidth=1.5))
            chart.add(Circle(x, y, 2.5, strokeColor=teal, fillColor=teal))
            previous = x, y
        story.append(chart)
        note = ('Leituras datadas com a origem indicada na cronologia. As lacunas continuam por apurar.'
                if unit == 'km' else 'Observações datadas. Os valores anunciados ou declarados não confirmam vendas.')
        story.append(para(note, 'note'))
    for line in report.splitlines():
        line = line.strip()
        if not line:
            story.append(Spacer(1, 4))
        else:
            style = 'heading' if re.match(r'^\d+\. ', line) else 'body'
            story.append(para(line, style))
    def decorate(canvas, document):
        w, h = A4
        canvas.saveState()
        canvas.setFillColor(ink); canvas.rect(0, h-42, w, 42, fill=1, stroke=0)
        canvas.setFillColor(colors.white); canvas.setFont('CarBotBold', 13); canvas.drawString(42,h-26,'CARBOT')
        canvas.setFont('CarBotSans', 9); canvas.drawRightString(w-42,h-26,'INVESTIGAÇÃO AUTOMÓVEL')
        canvas.setStrokeColor(colors.HexColor('#DCE5EB')); canvas.line(42, 40, w-42, 40)
        canvas.setFillColor(muted); canvas.setFont('CarBotSans', 8)
        canvas.drawString(42, 26, 'Uso pessoal | Não constitui certidão oficial')
        canvas.drawRightString(w-42, 26, f'Página {document.page}')
        canvas.restoreState()
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    data=output.getvalue()
    if len(data)>20*1024*1024:
        raise ValueError('PDF acima do limite de exportação.')
    return data
