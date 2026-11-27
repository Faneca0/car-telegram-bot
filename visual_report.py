"""Mobile-first CarBot visual report and safe Telegram presentation."""
import html
import io
import re
from datetime import date
from PIL import Image, ImageDraw, ImageFont

BG='#0B1322'; CARD='#152338'; INK='#F5F8FC'; MUTED='#A8B9CC'; TEAL='#57E0C6'; AMBER='#F5C778'; RED='#FF999E'; LINE='#30445C'


def font(size,bold=False):
    name='DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'
    try: return ImageFont.truetype(name,size)
    except OSError: return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/'+name,size)


def localized(value):
    text=str(value if value is not None else '')
    for en,pt in [('Petrol','Gasolina'),('Gasoline','Gasolina'),('Diesel','Diesel'),('Electric','Elétrico'),('Hybrid','Híbrido'),('Automatic','Automática'),('Manual','Manual')]:
        text=re.sub(r'\b'+en+r'\b',pt,text,flags=re.I)
    return text


def market_values(report):
    return re.search(r'(?m)^([\d ]+ € – [\d ]+ €) \| Mediana: ([\d ]+ €) \| Comparáveis: (\d+)',report)


def readings(analysis):
    records=[]
    for item in analysis.get('timeline',[]) or []:
        try:
            dt=date.fromisoformat(item['date']); km=item['mileage']
            if type(km) is int and 0<=km<=10_000_000 and dt<=date.today(): records.append((dt,km))
        except (KeyError,TypeError,ValueError): pass
    return sorted(set(records))[-12:]


def render_dashboard(identifier, fields, analysis, report, provider=None, demo=False, history=None):
    """Render PNG; no fabricated data, stock imagery or external calls."""
    W,H=1080,1560
    im=Image.new('RGB',(W,H),BG); d=ImageDraw.Draw(im)
    def txt(x,y,value,size=32,color=INK,bold=False,maxw=None):
        f=font(size,bold); s=' '.join(str(value).split()); maxw=maxw if maxw is not None else W-x-48
        if d.textlength(s,font=f)>maxw:
            while s and d.textlength(s+'…',font=f)>maxw: s=s[:-1]
            s+='…'
        d.text((x,y),s,font=f,fill=color)
    def panel(y,h): d.rounded_rectangle((42,y,W-42,y+h),radius=30,fill=CARD,outline=LINE,width=2)
    def rule(x1,y,x2): d.line((x1,y,x2,y),fill=LINE,width=2)
    def label(x,y,s): txt(x,y,s,25,MUTED,True)
    def heading(y,s): txt(72,y,s,27,TEAL,True)
    provider=provider or {}; remote=provider.get('fields') or {} if provider.get('status')=='ok' else {}
    model=' '.join(str(fields[k]) for k in ('make','model') if fields.get(k)) or 'Veículo não identificado'
    risk=str(analysis.get('risk_level','INDETERMINADO')).replace('MEDIO','MÉDIO')
    color={'ALTO':RED,'MÉDIO':AMBER,'BAIXO':TEAL}.get(risk,AMBER)
    records=readings(analysis); m=market_values(report)
    # Header
    d.rounded_rectangle((44,34,100,90),radius=14,fill=TEAL)
    d.line((57,67,70,79,88,48),fill=BG,width=6,joint='curve')
    txt(120,35,'CARBOT',42,INK,True)
    txt(120,86,'DOSSIÊ AUTOMÓVEL',23,TEAL,True)
    txt(700,52,'DEMONSTRAÇÃO' if demo else date.today().strftime('%d/%m/%Y'),24,MUTED,True,maxw=332)
    # Identity
    panel(138,278)
    txt(72,157,identifier,30,TEAL,True)
    txt(72,205,model,57,INK,True)
    spec=' · '.join(str(x) for x in (fields.get('year'),localized(remote.get('fuel')),f"{remote['power_hp']} hp" if remote.get('power_hp') else None,f"{remote['engine_size']} cm³" if remote.get('engine_size') else None) if x)
    if not remote: spec=' · '.join(str(x) for x in (fields.get('year'),localized(fields.get('engine'))) if x)
    txt(75,282,spec or 'Dados técnicos não disponíveis',33,MUTED)
    rule(72,337,1008)
    txt(75,354,'MyCarPlate · confirmar no DUA' if remote else ('DVSA MOT · identificação pela matrícula' if (history or {}).get('mot',{}).get('lookup_kind')=='registration' else 'Dados locais / declarados · ver detalhes'),26,MUTED)
    # Market
    panel(432,232); heading(451,'01  VALOR DE MERCADO')
    if m:
        txt(72,493,m.group(1),54,INK,True)
        txt(76,566,'Mediana: '+m.group(2)+'  •  '+m.group(3)+' comparáveis',32,TEAL)
        source='MyCarPlate' if 'MyCarPlate — estimativa' in report else 'TransparentCars'
        txt(76,615,source+' · preços de anúncio, não de venda',25,MUTED)
    else:
        txt(72,503,'Não apurado',48,INK,True); txt(76,583,'Dados insuficientes para uma estimativa.',30,MUTED)
    # Risk, no false reassurance
    panel(680,206); heading(700,'02  RISCO DOCUMENTAL')
    txt(72,745,risk,48,color,True); txt(76,810,'Confiança: '+str(analysis.get('confidence','BAIXA')),30,MUTED)
    # Odometer
    panel(902,326); heading(922,'03  QUILOMETRAGEM')
    distinct=len({a for a,b in records})
    if distinct>=2:
        lo=min(k for _,k in records); hi=max(k for _,k in records); span=max(1,hi-lo); days=max(1,(records[-1][0]-records[0][0]).days)
        coords=[(270+(a-records[0][0]).days/days*710,1146-(k-lo)/span*145) for a,k in records]
        for y,k in [(1001,hi),(1073,(hi+lo)//2),(1146,lo)]:
            rule(270,y,980); txt(73,y-15,f'{k:,}'.replace(',',' '),24,MUTED,maxw=190)
        for j in range(1,len(coords)):
            d.line((coords[j-1],coords[j]),fill=RED if records[j][1]<records[j-1][1] else TEAL,width=6)
        for x,y in coords: d.ellipse((x-6,y-6,x+6,y+6),fill=INK)
        txt(75,1173,f'{distinct} datas · {records[-1][0]:%m/%Y} · '+f'{records[-1][1]:,} km'.replace(',',' '),28,MUTED)
    else:
        txt(72,979,'Histórico insuficiente',42,AMBER,True)
        txt(76,1045,f'{distinct} datas com leituras utilizáveis',31,MUTED)
        if remote.get('reported_km') is not None:
            txt(76,1103,f"{remote['reported_km']:,} km indicados, sem data".replace(',',' '),29,INK)
        elif records:
            txt(76,1103,f'{records[-1][1]:,} km · {records[-1][0]:%d/%m/%Y}'.replace(',',' '),29,INK)
        txt(76,1170,'Sem gráfico quando faltam leituras datadas.',25,MUTED)
    # Coverage
    panel(1244,238); heading(1262,'04  COBERTURA DO HISTÓRICO')
    from history_sources import coverage
    rows=coverage(history) if history is not None else [('Acidentes, furtos e encargos','Não verificados'),('Campanhas de recolha','Ver detalhes'),('Estado mecânico','Requer inspeção')]
    for i,(name,status) in enumerate(rows):
        y=1305+i*40
        d.ellipse((76,y+9,89,y+22),fill=AMBER if i==0 else MUTED)
        txt(104,y,name,27,INK,maxw=560); txt(680,y,status,26,MUTED,maxw=325)
    txt(48,1510,'Apoio à decisão · não certifica o histórico ou o estado do veículo',24,MUTED)
    buf=io.BytesIO(); im.save(buf,format='PNG',optimize=True); return buf.getvalue()


def section_map(report):
    """Keep the original details available; split only at real section headings."""
    sections={'0':[]}; key='0'
    for line in report.splitlines():
        m=re.match(r'^([1-7])\. (.+)$',line)
        if m: key=m[1]; sections.setdefault(key,[])
        sections[key].append(line)
    return {k:'\n'.join(v).strip() for k,v in sections.items() if any(v)}


def format_sections(report):
    """Escape dynamic values and bound HTML chunks, including long single lines."""
    out=[]; current=''
    for line in report.splitlines():
        # Escape after splitting to keep entities intact. A raw code point contributes
        # at most six HTML characters; keep even very long lines bounded.
        parts=[]; piece=''; units=0
        for char in line:
            cost=len(html.escape(char).encode('utf-16-le'))//2
            if units+cost>3000:
                parts.append(piece); piece=''; units=0
            piece+=char; units+=cost
        parts.append(piece)
        for i,part in enumerate(parts):
            escaped=html.escape(part)
            if i==0 and (re.match(r'^[1-7]\. ',part) or part.startswith('DOSSIÊ AUTOMÓVEL')): escaped='<b>'+escaped+'</b>'
            candidate=current+'\n'+escaped if current else escaped
            if len(candidate.encode('utf-16-le'))//2>3300 and current:
                out.append(current.strip()); current=escaped
            else: current=candidate
    if current.strip(): out.append(current.strip())
    return [x for x in out if x]


def summary_text(identifier, fields, analysis, report, provider=None, history=None):
    """Concise HTML companion, not a second copy of the full report."""
    esc=lambda x: html.escape(str(x))
    m=market_values(report); provider=provider or {}
    name=' '.join(str(fields[k]) for k in ('make','model') if fields.get(k)) or 'Veículo não identificado'
    spec=' · '.join(str(v) for v in (fields.get('year'),localized(fields.get('engine'))) if v)
    lines=[f'<b>DOSSIÊ AUTOMÓVEL · {esc(identifier)}</b>',f'<b>{esc(name)}</b>']
    if spec: lines.append(esc(spec))
    if provider.get('status')=='ok': lines.append('<i>Fonte: MyCarPlate · confirma os dados no DUA.</i>')
    elif (history or {}).get('mot',{}).get('lookup_kind')=='registration': lines.append('<i>Fonte: DVSA MOT · identificação pela matrícula britânica.</i>')
    lines+=['',f'<b>Mercado:</b> {esc(m.group(1))} · mediana {esc(m.group(2))} ({esc(m.group(3))} comparáveis)' if m else '<b>Mercado:</b> não apurado',f'<b>Risco documental:</b> {esc(analysis.get("risk_level","INDETERMINADO"))} · confiança {esc(analysis.get("confidence","BAIXA"))}',f'<b>Quilometragem:</b> {esc(analysis.get("coverage",{}).get("usable_dates",0))} datas com leituras utilizáveis','Acidentes, furtos e encargos: não verificados.']
    if history is not None:
        from history_sources import coverage, mot_summary
        lines[-1]=' · '.join(esc(a)+': '+esc(b) for a,b in coverage(history))
        stats=mot_summary(history.get('mot'))
        if stats is not None:
            lines += ['', '<b>Inspeções oficiais DVSA' + (' (parcial)' if stats['partial'] else '') + ':</b>', f"{stats['tests']} testes · {stats['failed']} reprovações · {stats['readings']} leituras", f"{stats['defects']} defeitos/observações · {stats['major']} graves · {stats['dangerous']} perigosos", '<i>Ocorrências históricas, não diagnóstico atual.</i>']
    if '5. Custos de utilização em Portugal — estimativas' in report:
        costs=section_map(report).get('5','')
        fuel=next((line for line in costs.splitlines() if 'média diária DGEG' in line),None)
        scenario=next((line for line in costs.splitlines() if line.startswith('• 6 L/100 km:')),None)
        if fuel and scenario:
            lines.extend(['','<b>Custos em Portugal (estimativa):</b>',esc(fuel),esc(scenario),'15 000 km/ano; só combustível.'])
    if 'Para completar ou corrigir os dados' in report:
        lines+=['','<b>Completar dados (opcional)</b>','Marca | Modelo | Ano | Km | Preço | Motor','Usa - quando desconhecido. Confirma divergências no DUA.']
    lines+=['','Escolhe uma secção para consultar os resultados já obtidos.']
    return '\n'.join(lines)
