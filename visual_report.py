"""Readable Telegram dashboard, generated locally with Pillow. No stock photos."""
import io
import re
from datetime import date
from PIL import Image, ImageDraw, ImageFont

BG='#0C1727'; CARD='#17283B'; INK='#F3F7FC'; MUTED='#B8C9D9'; TEAL='#63D9C9'; AMBER='#F2C877'; RED='#FF9B9B'


def font(size,bold=False):
    name='DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'
    try: return ImageFont.truetype(name,size)
    except OSError: return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/'+name,size)


def render_dashboard(identifier, fields, analysis, report, provider=None, demo=False):
    """Returns PNG bytes; no fabricated readings or graph points."""
    W=1080; H=1560
    im=Image.new('RGB',(W,H),BG); d=ImageDraw.Draw(im)
    def txt(x,y,t,size=30,color=INK,bold=False):
        f=font(size,bold); t=str(t).replace('\n',' ')
        while len(t)>1 and d.textlength(t,font=f)>W-x-54: t=t[:-2]+'…'
        d.text((x,y),t,font=f,fill=color)
    def panel(y,h): d.rounded_rectangle((48,y,W-48,y+h),radius=25,fill=CARD)
    txt(52,42,'CARBOT  /  INVESTIGAÇÃO AUTOMÓVEL',25,TEAL,True)
    txt(52,88,identifier,64,INK,True)
    txt(56,176,'DEMONSTRAÇÃO — DADOS FICTÍCIOS' if demo else 'Relatório indicativo • '+date.today().strftime('%d/%m/%Y'),27,MUTED)
    panel(238,205)
    txt(80,259,'01  IDENTIFICAÇÃO',25,TEAL,True)
    txt(80,310,' '.join(str(fields[k]) for k in ('make','model') if fields.get(k)) or 'Veículo não identificado',44,INK,True)
    txt(80,379,' · '.join(str(fields[k]) for k in ('year','engine') if fields.get(k)) or 'Dados técnicos ainda indisponíveis',27,MUTED)
    panel(465,170)
    txt(80,488,'02  RISCO DOCUMENTAL',25,TEAL,True)
    risk=str(analysis.get('risk_level','INDETERMINADO')).replace('MEDIO','MÉDIO')
    color={'ALTO':RED,'MEDIO':AMBER,'MÉDIO':AMBER,'BAIXO':TEAL}.get(risk,AMBER)
    txt(80,535,risk,40,color,True)
    txt(80,587,'Confiança: '+str(analysis.get('confidence','BAIXA')),27,MUTED)
    panel(657,315)
    txt(80,680,'03  HISTÓRICO DE QUILOMETRAGEM',25,TEAL,True)
    records=[]
    for item in analysis.get('timeline',[]):
        try:
            dt=date.fromisoformat(item['date']); km=item['mileage']
            if type(km) is int and 0<=km<=10_000_000 and dt<=date.today(): records.append((dt,km))
        except (KeyError,TypeError,ValueError): pass
    records=sorted(set(records))[-12:]
    if len({a for a,b in records})>=2:
        lo=min(k for a,k in records); hi=max(k for a,k in records); span=max(1,hi-lo); days=max(1,(records[-1][0]-records[0][0]).days)
        txt(80,721,'Leituras registadas; autenticidade não certificada.',23,MUTED)
        coords=[(248+(a-records[0][0]).days/days*715,895-(k-lo)/span*125) for a,k in records]
        for y,k in [(770,hi),(832,(hi+lo)//2),(895,lo)]:
            d.line((248,y,963,y),fill='#31465C',width=2)
            d.text((80,y-14),f'{k:,}'.replace(',',' '),font=font(22),fill=MUTED)
        for j in range(1,len(coords)): d.line((coords[j-1],coords[j]),fill=RED if records[j][1]<records[j-1][1] else TEAL,width=5)
        for x,y in coords: d.ellipse((x-6,y-6,x+6,y+6),fill=INK)
        txt(80,918,records[0][0].strftime('%m/%Y')+'  →  '+records[-1][0].strftime('%m/%Y')+'   |   '+f'{records[-1][1]:,}'.replace(',',' ')+' km',26,MUTED)
    else:
        txt(80,755,'Histórico insuficiente',40,AMBER,True)
        txt(80,826,f'{len({a for a,b in records})} datas com leituras disponíveis',28,MUTED)
        txt(80,892,'Não confundir ausência de dados com ausência de fraude.',25,MUTED)
    panel(994,240)
    txt(80,1017,'04  VALOR DE MERCADO',25,TEAL,True)
    match=re.search(r'(?m)^([\d ]+ € – [\d ]+ €) \| Mediana: ([\d ]+ €) \| Comparáveis: (\d+)',report)
    if match:
        txt(80,1068,match.group(1),44,INK,True)
        txt(80,1133,'Mediana: '+match.group(2)+'  ·  '+match.group(3)+' comparáveis',28,MUTED)
        txt(80,1180,'Estimativa de anúncios, não de venda.',25,MUTED)
    else:
        txt(80,1072,'Não apurado',44,AMBER,True)
        txt(80,1140,'Sem dados de mercado suficientes.',28,MUTED)
    panel(1256,218)
    txt(80,1279,'05  COBERTURA DO HISTÓRICO',25,TEAL,True)
    for i,line in enumerate(['Acidentes / furtos / encargos: não verificados','Estado mecânico: requer inspeção independente','Fontes e limitações: consultar detalhes no chat']): txt(80,1328+i*40,line,27,MUTED)
    txt(52,1501,'CARBOT  •  Apoio à decisão, não certificação do veículo',25,MUTED)
    buf=io.BytesIO(); im.save(buf,format='PNG',optimize=True); return buf.getvalue()


def format_sections(report):
    """HTML headings with escaped dynamic content; each section fits Telegram."""
    import html
    sections=[]; current=[]
    icons=['🔎','📈','💶','🛡','⛽','📋','🔧']
    for line in report.splitlines():
        m=re.match(r'^([1-7])\. (.+)$',line)
        if m and current:
            sections.append('\n'.join(current).strip()); current=[]
        if m: current.append(f'<b>{icons[int(m[1])-1]} {html.escape(line)}</b>')
        elif line.startswith('DOSSIÊ AUTOMÓVEL'): current.append('<b>'+html.escape(line)+'</b>')
        else: current.append(html.escape(line))
    if current: sections.append('\n'.join(current).strip())
    # Group adjacent sections into readable Telegram messages without splitting HTML tags.
    grouped=[]; current=''
    for section in sections:
        if not section: continue
        candidate=(current+'\n\n'+section).strip()
        if current and len(candidate.encode('utf-16-le'))//2 > 3300:
            grouped.append(current); current=section
        else: current=candidate
    if current: grouped.append(current)
    return grouped
