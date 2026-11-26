"""Single-request report. No paid API or automatic scraping of manual portals."""
from datetime import date
import os
import re
from connectors import estimate_market, ConnectorError, _recall_summary
from investigation import search_links, PORTALS

PROFILE = 'declared_profile_v4'
UNKNOWN = {'', 'n/d', 'n/a', 'nd', 'unknown', 'none', '-', 'desconhecido', 'desconhecida', 'null', 'not applicable', 'not available'}


def known(v):
    return isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip().casefold() not in UNKNOWN and not str(v).casefold().startswith('a verificar')


def parse_profile(parts):
    """Marca | Modelo | Ano | Km | Preço [| Motor]. Use - for unknown numbers."""
    if len(parts) not in (4, 5, 6):
        raise ValueError('Formato: Marca | Modelo | Ano | Km | Preço (opcional) | Motor (opcional). Usa - quando desconhecido.')
    make, model, year, km = (p.strip() for p in parts[:4])
    if not all(known(p) and 1 <= len(p) <= 60 and all(c.isalnum() or c in ' .-+' for c in p) for p in (make, model)):
        raise ValueError('Marca ou modelo inválidos.')
    def integer(v, lo, hi):
        if v == '-': return None
        if not re.fullmatch(r'[0-9]{1,8}', v) or not lo <= int(v) <= hi:
            raise ValueError('Ano, km ou preço inválido. Usa números inteiros sem separadores ou -.')
        return int(v)
    result = {'make':make, 'model':model, 'year':integer(year,1950,date.today().year+1),
              'km':integer(km,0,1_000_000), 'price':integer(parts[4].strip(),1,10_000_000) if len(parts)>4 else None,
              'engine':parts[5].strip()[:80] if len(parts)>5 else None, 'declared_on':date.today().isoformat()}
    return result


def euros(n):
    return f'{n:,}'.replace(',', ' ')+' €'


def build_auto_report(identifier, kind, vehicle, analysis, notes, provider=None):
    vehicle = vehicle or {}
    profile = vehicle.get(PROFILE) or {}
    if not isinstance(profile, dict): profile = {}
    from plate_lookup import STATUS
    provider = provider or {}
    remote = provider.get("fields", {}) if provider.get("status")=="ok" else {}
    fields = {}; origins = {}; conflicts = []
    for field in ('make','model','year','engine'):
        official = vehicle.get(field)
        if field == 'model' and official == identifier: official = None
        declared = profile.get(field)
        if known(remote.get(field)):
            fields[field] = remote[field]; origins[field] = 'MyCarPlate; indicação do fornecedor'
            if any(known(v) and str(v).casefold()!=str(remote[field]).casefold() for v in (official, declared)): conflicts.append(field)
        elif known(official):
            fields[field] = official; origins[field] = str(vehicle.get('specs_source') or 'registo local anterior')
            if known(declared) and str(official).casefold() != str(declared).casefold(): conflicts.append(field)
        elif known(declared): fields[field] = declared; origins[field] = 'declarado pelo utilizador; não verificado'
    identity = all(k in fields for k in ('make','model','year'))
    lines = [f'DOSSIÊ AUTOMÓVEL — {identifier}', f'Risco documental: {analysis["risk_level"]} | Confiança: {analysis["confidence"]}',
             f'Risco mecânico: {analysis["technical_risk"]}', '', '1. Identificação']
    for key, label in [('make','Marca'),('model','Modelo'),('year','Ano'),('engine','Motor')]:
        lines.append(f'{label}: {fields[key]} ({origins[key]})' if key in fields else f'{label}: não identificado')
    if provider:
        lines.append('MyCarPlate: '+STATUS.get(provider.get('status'), 'Estado desconhecido.'))
        for key,label in [('version','Versão'),('fuel','Combustível'),('engine_size','Cilindrada (cm³)'),('power_hp','Potência (hp)'),('power_kw','Potência (kW)'),('engine_code','Código de motor'),('first_registration','Primeira matrícula'),('color','Cor'),('transmission','Caixa'),('co2','CO₂ (g/km)'),('vin','VIN')]:
            if known(remote.get(key)): lines.append(f'{label}: {remote[key]} (MyCarPlate)')
        if provider.get('inferred_omitted'): lines.append('Especificações inferidas pelo fornecedor omitidas.')
    if kind=='VIN':
        for note in [n for n in notes if n.get('source')=='NHTSA vPIC'][-1:]:
            lines.append(str(note.get('details') or '')[:700])
    if conflicts: lines.append('Divergência entre dados declarados e anteriores: '+', '.join(conflicts)+'. Confirma antes de valorar.')
    lines.extend(['','2. Quilometragem e histórico',f'Datas com leituras utilizáveis: {analysis["coverage"]["usable_dates"]} (não são datas de consultas ao bot).'])
    timeline=analysis.get('timeline') or []
    for e in timeline[-12:]: lines.append(f"• {e['date']}: {e['mileage']:,} km".replace(',',' ') + (' — verificado' if e.get('verified') else ' — não verificado'))
    if not timeline: lines.append('Sem leituras documentais utilizáveis.')
    km=profile.get('km'); price=profile.get('price')
    if type(km) is int and 0<=km<=1_000_000:
        lines.append(f'Km declarados: {km:,} km ({profile.get("declared_on", "data não indicada")}); não são leitura verificada.'.replace(',',' '))
        if timeline and km < timeline[-1]['mileage']: lines.append('A quilometragem declarada é inferior à última leitura do histórico; confirma antes da compra.')
    else:
        km=None
        if timeline:
            try:
                latest=timeline[-1]
                if (date.today()-date.fromisoformat(latest['date'])).days <= 365 and 0<=latest['mileage']<=1_000_000:
                    km=latest['mileage']
                    lines.append(f'Para estimar o mercado será usada a última leitura ({latest["date"]}), não necessariamente a atual.')
            except (ValueError,TypeError,KeyError): pass
    if remote.get('reported_km') is not None:
        lines.append(f'Última leitura indicada pelo MyCarPlate: {remote["reported_km"]} km, sem data documentada; excluída da cronologia.')
    for alert in analysis.get('alerts',[])[:8]: lines.append('• '+alert['message'])
    lines.extend(['','3. Avaliação de mercado'])
    provider_market=provider.get('market') if not conflicts else None
    if provider_market:
        lines.append(f"{euros(provider_market['low'])} – {euros(provider_market['high'])} | Mediana: {euros(provider_market['median'])} | Comparáveis: {provider_market['comps']}")
        lines.append('MyCarPlate — estimativa de anúncios por modelo/ano; não é preço de venda nem avaliação do estado ou km deste veículo.')
        if provider_market.get('as_of'): lines.append('Data da estimativa: '+provider_market['as_of'])
        if provider_market['comps']<5: lines.append('Amostra reduzida; confiança limitada.')
        if type(price) is int and price>0: lines.append('Preço pedido declarado: '+euros(price)+'.')
    elif identity and km is not None and not conflicts and not remote:
        try:
            market=estimate_market(str(fields['make']),str(fields['model']),int(fields['year']),km)
            if market['found']:
                lines.append(f"{euros(market['low'])} – {euros(market['high'])} | Mediana: {euros(market['median'])} | Comparáveis: {market['comps']}")
                if market.get('rough') or market.get('match_level') in (None,0): lines.append('Confiança limitada: amostra reduzida ou correspondência ampla.')
                if type(price) is int and price>0:
                    lines.append('Preço pedido: '+euros(price)+' — '+('abaixo' if price<market['low'] else 'acima' if price>market['high'] else 'dentro')+' da faixa.')
            else: lines.append(f"Sem comparáveis suficientes ({market['comps']}).")
            lines.append('TransparentCars: https://transparent.pt/pt/api (CC BY 4.0); preços de anúncio, não de venda, sem ajuste ao estado/versão.')
        except (ValueError, ConnectorError) as exc:
            lines.append('Avaliação indisponível: '+str(exc)[:250])
    else: lines.append('Sem avaliação: faltam marca/modelo/ano/km utilizáveis ou existem divergências. Não foi estimado um preço.')
    lines.extend(['','4. Campanhas de segurança'])
    # Notas históricas não têm chave de marca/modelo/ano nem prazo de validade.
    # O conector mantém cache por identidade técnica e validade de 24 horas.
    if identity and not conflicts and not remote and os.getenv('CONNECTORS_ALLOW_EXTERNAL','1').lower() in {'1','true','yes','on'}:
        try: lines.append(_recall_summary(str(fields['make']),str(fields['model']),str(fields['year'])))
        except (ConnectorError,ValueError): lines.append('Consulta NHTSA indisponível; não equivale a ausência de campanhas.')
    elif remote: lines.append('Confirma campanhas com o fabricante. Dados do fornecedor não reenviados a outros serviços.')
    else: lines.append('Sem identificação suficiente ou consulta desativada.')
    lines.append('UE (consulta manual): https://ec.europa.eu/safety-gate-alerts/')
    lines.extend(['','5. Custos de utilização — cenário ilustrativo, não específico do veículo',
                  '15 000 km/ano, 6 L/100 km, 1,70 €/L: 1 530 €/ano de combustível (127,50 €/mês).',
                  'IUC, manutenção, seguro e outros custos: não apurados. /custo permite personalizar.','',
                  '6. Acidentes, furtos, encargos, importação e inspeções',
                  'Não verificados automaticamente. Não interpretar ausência de dados como ausência de problemas.'])
    if kind=='PLATE':
        lines.extend([f'{label} (manual): {url}' for label,url in PORTALS['PT']])
    elif kind=='VIN': lines.append('NHTSA vPIC: https://vpic.nhtsa.dot.gov/decoder/ (cobertura sobretudo EUA).')
    lines.extend(['',search_links(identifier),'','7. Verificações antes da compra'])
    lines.extend('• '+q for q in analysis.get('questions',[])[:5])
    lines.append('• Verifica travões, pneus, fugas, arranque a frio e diagnóstico eletrónico numa oficina independente.')
    if not identity or (km is None and not provider_market) or conflicts:
        lines.extend(['','Para completar ou corrigir os dados, responde numa única mensagem (sem comandos):',
                      'Marca | Modelo | Ano | Km | Preço | Motor', 'Usa - quando desconhecido. Os dados ficam associados a este veículo como declarados.'])
    return '\n'.join(lines), fields
