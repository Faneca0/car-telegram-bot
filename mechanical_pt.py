"""V4.8 — local Portuguese mechanical advice, not a vehicle diagnosis.
No network, credentials, identifiers, AI or extra dependencies required.
Official source references kept in SOURCE_CATALOG for maintainers.
"""
import re
import unicodedata
from datetime import date

SOURCE_CATALOG = {
    'puretech': ('Stellantis Portugal, comunicado de 16/05/2025', 'https://www.media.stellantis.com/pt-pt/ds/press/stellantis-alarga-a-politica-de-indemnizacao-dos-clientes-europeus-relativamente-as-geracoes-anteriores-de-motores-puretech-1-0-e-1-2'),
    'bluehdi': ('Stellantis Portugal, comunicado de 03/07/2025', 'https://www.media.stellantis.com/pt-pt/corporate/press/stellantis-alarga-a-cobertura-especial-dos-motores-1-5-bluehdi-para-10-anos-ou-240-000-km-e-introduz-o-reembolso-retroativo-relativo-a-questoes-anteriores-para-os-clientes-europeus'),
    'urea': ('Peugeot Portugal, cobertura especial do depósito de ureia', 'https://www.peugeot.pt/apos-venda/deposito-ureia-cobertura-especial-alargada.html'),
}

def norm(value):
    if not isinstance(value, str): return ''
    return ' '.join(unicodedata.normalize('NFKD', value[:500]).encode('ascii','ignore').decode().lower().split())

def fuel_type(value):
    return {'petrol':'petrol','gasoline':'petrol','gasolina':'petrol','diesel':'diesel','gasoleo':'diesel','electric':'electric','eletrico':'electric','electricidade':'electric','hybrid':'hybrid','hibrido':'hybrid','plug-in hybrid':'hybrid','hibrido plug-in':'hybrid'}.get(norm(value))

def integer(value, low, high):
    if type(value) is int: n=value
    elif isinstance(value,str) and re.fullmatch(r'[0-9]{1,5}', value.strip()): n=int(value)
    else: return None
    return n if low <= n <= high else None

def advice(fields, provider=None):
    # Never combine partial remote and local identities into a fictional engine.
    remote=(provider or {}).get('fields') if (provider or {}).get('status')=='ok' else None
    data=remote if isinstance(remote,dict) and remote else (fields or {})
    make=norm(data.get('make')); version=norm(data.get('version'))+' '+norm(data.get('engine'))
    year=integer(data.get('year'),1886,date.today().year+1)
    cc=integer(data.get('engine_size'),1,20000)
    fuel=fuel_type(data.get('fuel'))
    # Explicit engine description can guide checks, but conflicting structured fuel wins by suppressing matches.
    pure=bool(re.search(r'\bpure\s*tech\b',version))
    blue=bool(re.search(r'\bblue\s*hdi\b',version))
    litre=lambda x: bool(re.search(r'(?<!\d)'+x+r'(?!\d)',version))
    petrol_size=cc in (999,1199) or (cc is None and (litre(r'1[.,]0') or litre(r'1[.,]2')))
    diesel_size=cc==1499 or (cc is None and litre(r'1[.,]5'))
    group=make in {'peugeot','citroen','opel','ds','ds automobiles'}
    lines=['Análise mecânica — Portugal (catálogo local, revisto em 27/11/2026)',
           'Problemas de famílias de motores e verificações preventivas; não são avarias detetadas neste veículo.']
    if not data or not make: lines.append('Identificação técnica insuficiente para selecionar uma família de motor.')
    elif remote: lines.append('Dados técnicos indicados pelo fornecedor; versão e código de motor a confirmar.')
    else: lines.append('Dados locais/declarados; versão e código de motor não verificados.')
    matches=[]
    if group and petrol_size and fuel in (None,'petrol','hybrid') and (year is None or year>=2012) and (pure or fuel=='petrol'):
        matches.append('puretech')
        lines.extend(['• '+('Família PureTech indicada' if pure else 'Possível família PureTech — cilindrada e marca compatíveis, versão não identificada')+': nas gerações anteriores 1.0/1.2 há casos documentados de consumo de óleo e degradação precoce da correia de distribuição.',
                      '  Verificar versão, tipo de distribuição, histórico de óleo e manutenção e estado da correia se equipada. Confirmar elegibilidade de cobertura com a marca.',
                      '  Fonte: '+SOURCE_CATALOG['puretech'][0]+'.'])
    if group and diesel_size and fuel in (None,'diesel') and (year is None or year>=2017) and (blue or fuel=='diesel' or (make=='opel' and litre(r'1[.,]5'))):
        matches.append('bluehdi')
        lines.extend(['• '+('Família 1.5 BlueHDi indicada' if blue else 'Possível 1.5 BlueHDi/1.5 D — identificação exata por confirmar')+': desgaste da corrente das árvores de cames documentado em motores fabricados de outubro de 2017 a janeiro de 2023.',
                      '  Verificar data de produção do motor (não confundir com matrícula), intervenções e ruídos anormais. Confirmar campanha/cobertura com a marca.',
                      '  Fonte: '+SOURCE_CATALOG['bluehdi'][0]+'.'])
    if make=='peugeot' and blue and fuel in (None,'diesel') and (year is None or year>=2014):
        matches.append('urea')
        lines.extend(['• Depósito de ureia/AdBlue: existe cobertura especial para determinados veículos fabricados entre janeiro de 2014 e agosto de 2020; confirmar equipamento e data de produção.',
                      '  Verificar avisos do sistema SCR e comprovativos de reparação.', '  Fonte: '+SOURCE_CATALOG['urea'][0]+'.'])
    if not matches: lines.append('Sem correspondência documentada neste catálogo limitado; não significa ausência de problemas conhecidos.')
    lines.append('Verificações preventivas (não são falhas documentadas):')
    if fuel=='electric': lines.append('• Estado de saúde da bateria de tração, histórico de carregamento, carregamento AC/DC se equipado e diagnóstico de alta tensão em oficina qualificada.')
    elif fuel=='hybrid': lines.append('• Diagnóstico da bateria de tração e do sistema híbrido, arrefecimento e manutenção do motor térmico, conforme versão.')
    elif fuel=='diesel' or (fuel is None and blue): lines.append('• Arranque a frio, injeção, turbo, EGR, filtro de partículas e SCR, quando equipados; verificar histórico de óleo e distribuição.')
    elif fuel=='petrol' or (fuel is None and pure): lines.append('• Arranque a frio, ignição, fugas e consumo de óleo; confirmar tipo e plano de distribuição do motor.')
    else: lines.append('• Confirmar motorização e equipamento antes de definir o plano de inspeção.')
    trans=norm(data.get('transmission'))
    if re.search(r'\b(automatic[ao]?|auto|dsg|dct|cvt|eat[68])\b',trans): lines.append('• Caixa automática: verificar funcionamento, fugas e histórico de manutenção segundo a especificação da caixa.')
    elif re.search(r'\bmanual\b',trans): lines.append('• Caixa manual: verificar embraiagem, engrenamento e ruídos.')
    lines.append('• Confirmar faturas, plano de manutenção da versão e diagnóstico independente. Sem estimativa de avarias ou custos sem evidência.')
    return lines

def enrich(report, fields, provider=None):
    marker='7. Verificações antes da compra\n'
    if marker not in report or 'Análise mecânica — Portugal (catálogo local' in report: return report
    if 'Divergência entre dados declarados e anteriores:' in report:
        lines=['Análise mecânica — Portugal (catálogo local, revisto em 27/11/2026)', 'Dados técnicos divergentes: correspondências de motor suspensas até confirmar a identidade.']
    else: lines=advice(fields,provider)
    return report.replace(marker, marker+'\n'.join(lines)+'\n\n',1)
