"""CarBot V8.1 financial estimates from independent, identity-linked evidence."""
import os
from datetime import date
from decimal import Decimal as D

import document_specs
import fiscal_pt
import technical_catalogues
from eu_market import FUEL_CODES, normalized, stamp
from portugal_costs import fuel_price, money, number

ASSUMPTIONS = 'Regime geral de ligeiros de passageiros. Fonte: tabelas da AT. Confirma os dados no CoC ou na DAV.'
PROJECTION = ('Cenário a preços e IUC constantes. Outras despesas anuais incluem os montantes '
              'declarados para seguro, manutenção, portagens e encargos. A revenda depende do valor indicado.')


def country(value):
    for name, aliases in document_specs.COUNTRIES.items():
        if value == name:
            return aliases[0].upper()
    return value if value in fiscal_pt.IUC_COUNTRIES else None


def quantity(value):
    parts = str(value or '').split()
    return number(parts[0], 0, 10_000_000) if parts else None


def taxes(doc, today, kind):
    first = stamp(doc.get('first_registration'))
    current = stamp(doc.get('portuguese_registration'))
    first_country = country(doc.get('first_country'))
    fuel = FUEL_CODES.get(normalized(doc.get('fuel')))
    thermal = FUEL_CODES.get(normalized(doc.get('thermal_fuel')))
    powertrain = FUEL_CODES.get(normalized(doc.get('powertrain')))
    if normalized(doc.get('powertrain')) in {'combustao', 'combustion'}:
        powertrain = 'combustion'
    if fuel in ('hybrid', 'plug-in'):
        powertrain = powertrain or fuel
    elif fuel in fiscal_pt.FUELS:
        thermal = thermal or fuel
    if fuel == 'electric' and not any(key in doc for key in ('thermal_fuel', 'displacement')):
        thermal = fuel
    elif fuel == 'electric' or thermal == 'electric':
        thermal = None
    if doc.get('thermal_fuel') and not FUEL_CODES.get(normalized(doc['thermal_fuel'])):
        thermal = None
    if first == current and first is not None and not doc.get('first_country'):
        first_country = 'PT'
    cc = quantity(doc.get('displacement'))
    emissions = {cycle: quantity(doc.get(f'co2_{cycle.lower()}')) for cycle in ('NEDC', 'WLTP')}
    cycle = doc.get('co2_cycle')
    missing_cycle = cycle is None
    if cycle in emissions:
        emissions = {cycle: emissions[cycle] if f'co2_{cycle.lower()}' in doc else quantity(doc.get('co2'))}
    elif all(val is None for val in emissions.values()):
        has_labelled_value = any(f'co2_{cycle.lower()}' in doc for cycle in emissions)
        emissions = dict.fromkeys(emissions, None if has_labelled_value else quantity(doc.get('co2')))
    else:
        emissions = {cycle: amount for cycle, amount in emissions.items() if amount is not None}
    iuc_rows, isv_rows = [], []
    iuc_value = isv_value = None
    iuc_values, isv_values = [], []
    origin = country(doc.get('previous_country'))
    importing = not doc.get('portuguese_registration') and (
        origin not in (None, 'PT') or bool(doc.get('import_status')) or any(key in doc for key in document_specs.BUDGET_FIELDS))
    status = {'novo': 'new', 'new': 'new', 'usado': 'used', 'used': 'used'}.get(normalized(doc.get('import_status')))
    admission = stamp(doc.get('approval_date')) or today
    particles = 'undocumented' if doc.get('particles') == 'Sem comprovativo' else quantity(doc.get('particles'))
    if current and first and current < first:
        current = None
    for cycle_name, co2 in emissions.items():
        try:
            fiscal_pt.required(doc.get('vehicle_class') == 'M1', 'categoria documental M1')
            if kind == 'PLATE' or current or importing:
                regime, amount = fiscal_pt.iuc(year=today.year, first=first, country=first_country,
                                               fuel=thermal, cc=cc, co2=co2, cycle=cycle_name)
                iuc_values.append(amount)
                label = regime if regime != 'Categoria B' else f'{regime} · {cycle_name}'
                iuc_rows.append((label, money(amount) + '/ano'))
            else:
                iuc_rows.append(('IUC por apurar', 'Confirma a matrícula portuguesa ou o cenário de legalização.'))
        except ValueError as exc:
            iuc_rows.append(('IUC por apurar', f'Necessário: {exc}.'))
        if importing:
            try:
                fiscal_pt.required(doc.get('vehicle_class') == 'M1', 'categoria documental M1')
                fiscal_pt.required('approval_date' not in doc or stamp(doc['approval_date']), 'data de introdução no consumo')
                fiscal_pt.required(status != 'used' or first_country in fiscal_pt.EU - {'PT'},
                                   'primeira matrícula definitiva comunitária')
                regime, amount = fiscal_pt.isv(
                    admission=admission, origin=origin, status=status, first=first, fuel=thermal, cc=cc, co2=co2,
                    cycle=cycle_name, particles=particles, powertrain=powertrain,
                    electric_range=quantity(doc.get('electric_range')), euro=doc.get('euro'),
                    dav_deadline=stamp(doc.get('dav_deadline')),
                )
                isv_values.append(amount)
                label = regime if thermal == 'electric' else f'{regime} · {cycle_name}'
                isv_rows.append((label, money(amount)))
            except ValueError as exc:
                isv_rows.append(('ISV por apurar', f'Necessário: {exc}.'))
    if missing_cycle and any('Categoria B' in label for label, _ in iuc_rows):
        iuc_rows.append(('Ciclo fiscal por confirmar', 'Cenários condicionados ao ciclo indicado no CoC/DAV.'))
    if missing_cycle and isv_values and thermal != 'electric':
        isv_rows.append(('Ciclo fiscal por confirmar', 'Confirma o ciclo do CoC/DAV antes de fechar o orçamento.'))
    if len(set(iuc_values)) == 1 and len(iuc_values) == len(emissions) and (
            not missing_cycle or len(emissions) == 2 or not any('Categoria B' in label for label, _ in iuc_rows)):
        iuc_value = iuc_values[0]
    if len(set(isv_values)) == 1 and len(isv_values) == len(emissions) and (not missing_cycle or thermal == 'electric'):
        isv_value = isv_values[0]
    if not isv_rows:
        isv_rows.append(('ISV por apurar', 'Indica a proveniência UE e a condição para ISV do veículo a legalizar.'))
    return list(dict.fromkeys(iuc_rows)), list(dict.fromkeys(isv_rows)), iuc_value, isv_value, importing, admission


def energy(doc, today):
    fuel = FUEL_CODES.get(normalized(doc.get('fuel')))
    thermal = FUEL_CODES.get(normalized(doc.get('thermal_fuel'))) or fuel
    powertrain = FUEL_CODES.get(normalized(doc.get('powertrain'))) or fuel
    km = quantity(doc.get('annual_km'))
    assumed = km is None and 'annual_km' not in doc
    if assumed:
        km = D(15000)
    if km is None:
        return [('Energia por apurar', 'Confirma as declarações de quilometragem anual.')], None
    candidates = technical_catalogues.consumption(doc, today, number)
    rows = [('Distância anual', f'{km:f} km · {"cenário" if assumed else "declarada"}')]
    values = []
    weighted = doc.get('weighted_consumption_cycle')
    matched_weighted = weighted in ('NEDC', 'WLTP')
    if powertrain == 'plug-in':
        rows.append(('Híbrido plug-in', 'Cenário com consumos combinados ponderados do mesmo ensaio. Confirma o perfil de carregamento.'))
    for field, tariff_key, unit, active in (
        ('fuel_consumption', 'fuel_tariff', 'L', powertrain in ('hybrid', 'plug-in')
         or thermal in fiscal_pt.FUELS),
        ('consumption', 'electric_tariff', 'kWh', powertrain in ('electric', 'plug-in')),
    ):
        if not active:
            continue
        rate = quantity(doc.get(field))
        source = 'documento associado'
        cycle = weighted if powertrain == 'plug-in' else None
        if field not in doc and field in candidates:
            rate, cycle, source = candidates[field]
            matched_weighted = False
        tariff = quantity(doc.get(tariff_key))
        price_source = 'preço declarado'
        if tariff_key not in doc:
            if unit == 'L':
                result = fuel_price(thermal)
                if result:
                    tariff, price_source = result['price'], f"DGEG · {result['date']}"
            else:
                tariff = number(os.getenv('CARBOT_ELECTRIC_TARIFF_EUR_KWH'), 0, 20)
                price_source = 'tarifa configurada'
        if rate is None:
            rows.append((f'{unit} · consumo por apurar', 'Necessário consumo homologado.'))
            values.append(None)
            continue
        volume = km * rate / 100
        basis = f'{rate.normalize():f} {unit}/100 km · {source}' + (f' · {cycle}' if cycle else '')
        rows.append((f'{unit} · consumo anual', f'{volume.normalize():f} {unit} · {basis}'))
        if tariff is None:
            rows.append((f'{unit} · custo por apurar', 'Necessário preço unitário.'))
            values.append(None)
            continue
        amount = volume * tariff
        values.append(amount)
        rows.append((f'{unit} · custo anual', f'{money(amount)} · {tariff.normalize():f} €/{unit} · {price_source}'))
    if not values:
        rows.append(('Energia por apurar', 'Necessário combustível ou tipo de propulsão documental.'))
    if powertrain == 'plug-in' and not matched_weighted and values and all(val is not None for val in values):
        rows.append(('Total combinado por apurar', 'Confirma que ambos os consumos pertencem ao mesmo ensaio combinado ponderado.'))
        return rows, None
    return rows, sum(values) if values and all(val is not None for val in values) else None


def project(acquisition, annual_tax, annual_energy, doc, repair_quotes=()):
    expenses = quantity(doc.get('annual_expenses'))
    annual = (annual_tax, annual_energy, expenses)
    missing = [name for name, value in zip(('aquisição', 'IUC', 'energia', 'outras despesas'), (acquisition, *annual))
               if value is None]
    known = [value for value in annual if value is not None]
    rows = []
    for years in (1, 3, 5):
        resale = quantity(doc.get(f'resale_{years}'))
        label = f'{years} ano' if years == 1 else f'{years} anos'
        if acquisition is None and not known:
            rows.append((label, 'Por apurar'))
            continue
        total = (acquisition or D(0)) + years * sum(known)
        text = f'{money(total)} · ' + ('subtotal conhecido' if missing else 'desembolso acumulado')
        if resale is not None and not missing:
            text += f' · custo líquido {money(total - resale)}'
        if len(repair_quotes) == 1:
            low, high = repair_quotes[0]
            extra = money(total + low) if low == high else f'{money(total + low)}–{money(total + high)}'
            text += f' · com intervenção orçamentada: {extra}'
        rows.append((label, text))
    if len(repair_quotes) == 1:
        low, high = repair_quotes[0]
        rows.append(('Intervenção única orçamentada', money(low) if low == high else f'{money(low)}–{money(high)}'))
    if len(repair_quotes) > 1:
        rows.append(('Orçamentos de oficina', 'Confirma se os trabalhos se sobrepõem antes de adicionar os valores à projeção.'))
    if missing:
        rows.append(('Elementos por apurar', ', '.join(missing)))
    if any(quantity(doc.get(f'resale_{year}')) is None for year in (1, 3, 5)):
        rows.append(('Desvalorização', 'Indica a revenda estimada a 1, 3 e 5 anos para obter o custo líquido.'))
    return rows


def build(document_rows, kind, price, listings, market, *, today=None, repair_quotes=()):
    today = today or date.today()
    labels = dict(document_rows)
    doc = {key: labels[label] for key, (label, _) in document_specs.FIELDS.items() if label in labels}
    iuc_rows, isv_rows, iuc, isv, importing, admission = taxes(doc, today, kind)
    energy_rows, annual = energy(doc, today)
    budget = {}
    import_rows = document_specs.import_budget(document_rows, price, listings, calculated_isv=isv, summary=budget)
    import_total = budget.get('total')
    pt_median = market.get('pt_median')
    if import_total is not None and pt_median is not None:
        import_rows.append(('Mediana PT · preços pedidos', money(D(str(pt_median)))))
        import_rows.append(('Diferença · importação menos mediana PT', money(import_total - D(str(pt_median)))))
    elif import_rows:
        import_rows.append(('Comparação PT por apurar', 'Necessário orçamento completo e anúncios portugueses comparáveis.'))
    acquisition = import_total if importing or import_rows else number(price, 1, 10_000_000)
    if not import_rows:
        import_rows = [('Orçamento por apurar', 'Indica a origem UE, o preço pedido, transporte, legalização e IVA adicional aplicável.')]
    initial = []
    if acquisition is not None and len(repair_quotes) == 1:
        low, high = repair_quotes[0]
        total = money(acquisition + low)
        if low != high:
            total += '–' + money(acquisition + high)
        initial = [('Aquisição estimada', money(acquisition)),
                   ('Subtotal com a intervenção orçamentada', total)]
    return {
        'iuc': (f'IUC · {today.year}', iuc_rows, ASSUMPTIONS),
        'isv': (f'ISV · {admission.year}', isv_rows, ASSUMPTIONS +
                f' Data do cenário: {admission:%d/%m/%Y}.'),
        'importacao': ('Orçamento de importação', import_rows,
                       f'Introdução no consumo usada no cenário: {admission:%d/%m/%Y}. '
                       'IVA e restantes despesas exigem montantes explícitos, incluindo zero se aplicável.'),
        'energia': ('Combustível e carregamento', energy_rows, 'Consumo homologado. Perdas e taxas fixas excluídas.'),
        'custo_inicial': ('Compra com intervenção orçamentada', initial,
                          'Cenário com um orçamento associado. A urgência e os restantes custos exigem confirmação.'),
        'propriedade': ('Custos de propriedade · projeção', project(acquisition, iuc, annual, doc, repair_quotes), PROJECTION),
    }
