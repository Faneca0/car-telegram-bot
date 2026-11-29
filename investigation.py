"""Consultas públicas e ferramentas de pré-compra, sem API paga.
Não associa automaticamente matrículas de países diferentes ao mesmo VIN.
"""
from datetime import date, datetime
from urllib.parse import urlencode
from decimal import Decimal, InvalidOperation
import json
import os
import re
import requests
from connectors import ConnectorError, _cache_get, _cache_set, _cache_key

RDW_URL = 'https://opendata.rdw.nl/resource/m9d7-ebf2.json'
RDW_SOURCE = 'https://opendata.rdw.nl/Voertuigen/Open-Data-RDW-Gekentekende_voertuigen/m9d7-ebf2'
PORTALS = {
    'PT': [('Identificação indicativa', 'https://checkviatura.pt/'), ('Seguro', 'https://www.asf.com.pt/pt/web/site-fga/verificar-matr%C3%ADcula'), ('Matrículas canceladas', 'https://www.imt-ip.pt/matriculas-canceladas/')],
    'GB': [('Histórico MOT (matrícula britânica)', 'https://www.gov.uk/check-mot-history')],
    'FR': [('HistoVec (relatório partilhado pelo vendedor)', 'https://histovec.interieur.gouv.fr/histovec/')],
    'NL': [('Registo público RDW', 'https://ovi.rdw.nl/'), ('Relatório do proprietário', 'https://www.rdw.nl/uw-voertuig-en-uw-gegevens/informatie-over-uw-voertuig/rdw-voertuigrapport-aanvragen')],
    'BE': [('Car-Pass (pedir ao vendedor; emissão pode ser paga)', 'https://www.car-pass.be/')],
    'DE': [('Campanhas de recolha KBA', 'https://www.kba.de/')],
    'US': [('Descodificação VIN', 'https://vpic.nhtsa.dot.gov/decoder/'), ('Campanhas de recolha', 'https://www.nhtsa.gov/recalls'), ('NICB VINCheck (cobertura limitada)', 'https://www.nicb.org/vincheck')],
}
COUNTRIES = {'UK':'GB','GB':'GB','PT':'PT','FR':'FR','NL':'NL','BE':'BE','DE':'DE','US':'US'}


def normalize_country(country):
    c = COUNTRIES.get(str(country).strip().upper())
    if not c:
        raise ValueError('País não suportado: PT, GB, FR, NL, BE, DE ou US.')
    return c


def _public_text(value, limit=100):
    if not isinstance(value, (str,int)) or isinstance(value,bool):
        return ''
    return ' '.join(str(value).split())[:limit]


def _rdw_date(value):
    try:
        return datetime.strptime(str(value), '%Y%m%d').date().isoformat() if re.fullmatch(r'[0-9]{8}',str(value)) else None
    except ValueError:
        return None


def _rdw_request(plate):
    fields = 'kenteken,merk,handelsbenaming,datum_eerste_toelating,datum_eerste_tenaamstelling_in_nederland,vervaldatum_apk,tellerstandoordeel,jaar_laatste_registratie_tellerstand,wam_verzekerd'
    try:
        with requests.get(RDW_URL, params={'kenteken':plate,'$select':fields,'$limit':2}, timeout=(4,12), allow_redirects=False, stream=True, headers={'Accept':'application/json'}) as r:
            if r.status_code != 200:
                raise ConnectorError('RDW indisponível ou limite de consultas atingido.')
            raw = bytearray()
            for chunk in r.iter_content(8192):
                raw.extend(chunk)
                if len(raw)>200_000:
                    raise ConnectorError('Resposta RDW acima do limite.')
        rows=json.loads(raw)
    except (requests.RequestException, ValueError, UnicodeError):
        raise ConnectorError('Falha de comunicação ou resposta RDW inválida.') from None
    if not isinstance(rows,list) or len(rows)>1 or (rows and (not isinstance(rows[0],dict) or rows[0].get('kenteken')!=plate)):
        raise ConnectorError('Resposta RDW ambígua ou identidade incompatível.')
    return rows[0] if rows else None


def rdw_lookup(registration):
    if not isinstance(registration,str) or not re.fullmatch(r'[A-Za-z0-9 -]{6,10}',registration):
        raise ValueError('Matrícula neerlandesa inválida.')
    plate=re.sub(r'[ -]','',registration).upper()
    if not re.fullmatch(r'[A-Z0-9]{6}',plate) or not re.search('[A-Z]',plate) or not re.search('[0-9]',plate):
        raise ValueError('Indica a matrícula neerlandesa original (6 caracteres, sem contar hífenes).')
    if os.getenv('CONNECTORS_ALLOW_EXTERNAL','1').strip().lower() not in {'1','true','yes','on'}:
        raise ConnectorError('Consultas externas desativadas.')
    key=_cache_key('rdw-v2',plate)
    result=_cache_get(key,12)
    if isinstance(result,dict) and result.get('plate')==plate and type(result.get('found')) is bool:
        return result
    row=_rdw_request(plate)
    result={'plate':plate,'found':row is not None,'consulted':date.today().isoformat()}
    if row is not None:
        result.update(make=_public_text(row.get('merk')),model=_public_text(row.get('handelsbenaming')),
            first_registration=_rdw_date(row.get('datum_eerste_toelating')),
            first_registration_nl=_rdw_date(row.get('datum_eerste_tenaamstelling_in_nederland')),
            apk_expiry=_rdw_date(row.get('vervaldatum_apk')),
            odometer_judgment=_public_text(row.get('tellerstandoordeel')),
            last_odometer_year=_public_text(row.get('jaar_laatste_registratie_tellerstand'),4), insurance=_public_text(row.get('wam_verzekerd')))
    _cache_set(key,result)
    return result


def rdw_report(data):
    lines=[f"RDW — Países Baixos | {data['plate']}",f"Consulta: {data['consulted']}"]
    if not data['found']:
        lines.append('Sem registo devolvido. Não demonstra que o veículo nunca foi registado, nem ausência de problemas.')
    else:
        lines.extend([f"Marca/modelo: {data.get('make') or 'N/D'} {data.get('model') or 'N/D'}",
            f"Primeira admissão: {data.get('first_registration') or 'N/D'}",
            f"Primeiro registo NL: {data.get('first_registration_nl') or 'N/D'}",
            f"Validade APK indicada: {data.get('apk_expiry') or 'N/D'}"])
        status=data.get('odometer_judgment','').casefold()
        labels={'logisch':'Sequência considerada lógica pelo RDW; não garante ausência de fraude.',
                'onlogisch':'ALERTA: sequência considerada ilógica pelo RDW. Solicita comprovativos.',
                'geen oordeel':'Sem avaliação conclusiva pelo RDW.'}
        lines.append('Coerência do odómetro: '+labels.get(status,'Não determinada; valor da fonte: '+(data.get('odometer_judgment') or 'N/D')))
        lines.append('Ano do último registo de odómetro: '+(data.get('last_odometer_year') or 'N/D'))
        insurance={'ja':'Seguro obrigatório registado','nee':'Sem seguro obrigatório registado'}.get(str(data.get('insurance','')).casefold(),'Não apurado')
        lines.append('Seguro (RDW, à data da consulta): '+insurance+'. Não indica sinistros nem seguradora.')
    lines.extend(['Não fornece leituras individuais de km nem comprova acidentes ou identidade VIN. Não é incorporado automaticamente num histórico português.', 'Fonte: '+RDW_SOURCE])
    return '\n'.join(lines)


def portal_report(country):
    country=normalize_country(country)
    return '\n'.join([f'Fontes — {country} (consultas manuais; não executadas pelo bot)']+[f'{name}: {url}' for name,url in PORTALS[country]]+['Campanhas europeias: https://ec.europa.eu/safety-gate-alerts/', 'Envia documentos ou resultados que já possuas. Não é necessário comprar relatórios.'])


def search_links(identifier):
    if not isinstance(identifier,str) or not re.fullmatch(r'(?:[A-HJ-NPR-Z0-9]{17}|[A-Z0-9]{2}-[A-Z0-9]{2}-[A-Z0-9]{2})',identifier):
        raise ValueError('Seleciona primeiro um VIN ou matrícula portuguesa.')
    # Links para pesquisa humana, nunca pedidos automáticos ao motor de pesquisa.
    queries=[('Ocorrências públicas',f'"{identifier}"'),('Anúncios públicos',f'"{identifier}" (carro OR auto OR vehicle)'),('Leilões/danos',f'"{identifier}" (auction OR salvage OR damage OR acidente)')]
    return '\n'.join(['Pesquisa aberta — links manuais (não consultados pelo bot). Ao abrir, envias o identificador ao motor de pesquisa. Confirma VIN e datas de cada resultado.']+[f'{label}: https://www.google.com/search?'+urlencode({'q':q}) for label,q in queries]+['Não encontrar resultados não significa ausência de histórico. Não publiques dados pessoais de proprietários.'])


def ownership_cost(parts):
    electric = bool(parts and parts[0].casefold().startswith('eletrico '))
    if electric:
        parts = [parts[0].split(None, 1)[1], *parts[1:]]
    if len(parts)!=5:
        raise ValueError('Formato: /custo km/ano | litros/100km | €/litro | IUC/ano | manutenção/ano. Para um elétrico, começa por /custo eletrico km/ano e usa kWh/100 km e €/kWh.')
    try:
        if any(not re.fullmatch(r'[0-9]{1,7}(?:[.,][0-9]{1,3})?',p) for p in parts):
            raise ValueError
        km,consumption,price,tax,maintenance=[Decimal(p.replace(',','.')) for p in parts]
        if not (0<=km<=200000 and 0<consumption<=(100 if electric else 50) and 0<price<=10 and 0<=tax<=20000 and 0<=maintenance<=100000):
            raise ValueError
    except (ValueError,InvalidOperation):
        raise ValueError('Valores inválidos. Usa números positivos e decimais sem separador de milhares.') from None
    fuel=km*consumption*price/100
    total=fuel+tax+maintenance
    euros=lambda n: f'{n:,.2f}'.replace(',',' ').replace('.',',')+' €'
    return '\n'.join(['Estimativa de custos — valores fornecidos por ti',f'{"Carregamento" if electric else "Combustível"}/ano: {euros(fuel)}',f'IUC/ano: {euros(tax)}',f'Manutenção/ano: {euros(maintenance)}',f'Total/ano: {euros(total)}',f'Média/mês: {euros(total/12)}','Não inclui seguro, financiamento, portagens, desvalorização ou reparações não previstas. Não é cálculo fiscal oficial.'])


def import_cost(parts):
    """Sum one-time import costs without assuming an unknown tax is zero."""
    labels = ('Preço do veículo', 'Transporte', 'Legalização e outras despesas',
              'ISV indicado', 'IVA adicional e direitos aduaneiros')
    if len(parts) != len(labels):
        raise ValueError('Formato: /importacao preço | transporte | legalização | ISV | IVA adicional e direitos')
    amounts = []
    for value in parts:
        if value == '-':
            amounts.append(None)
        elif re.fullmatch(r'[0-9]{1,7}(?:[.,][0-9]{1,2})?', value):
            amounts.append(Decimal(value.replace(',', '.')))
        else:
            raise ValueError('Usa montantes em euros sem separador de milhares. Usa - para valores desconhecidos.')
    if amounts[0] is None or amounts[0] <= 0:
        raise ValueError('Indica um preço de compra superior a zero.')

    def euros(amount):
        return f'{amount:,.2f}'.replace(',', ' ').replace('.', ',') + ' €'

    lines = ['Orçamento de importação · valores indicados']
    for label, amount in zip(labels, amounts):
        lines.append(f'{label}: {euros(amount) if amount is not None else "por apurar"}')
    known = sum(amount for amount in amounts if amount is not None)
    if None in amounts:
        lines.append(f'Subtotal conhecido: {euros(known)}. Faltam valores para fechar o total.')
    else:
        lines.append(f'Total estimado até à legalização: {euros(known)}.')
    lines.append('Confirma o ISV e os impostos aplicáveis com a AT. Inclui apenas IVA a pagar à parte do preço de compra. IUC e utilização ficam em /custo.')
    return '\n'.join(lines)
