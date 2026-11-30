"""Checks and comparisons for a vehicle with independently sourced mechanical evidence."""
from calendar import monthrange
from datetime import date

OPERATIONS = {
    'oleo_motor': 'óleo e filtro do motor', 'filtro_combustivel': 'filtro de combustível',
    'filtro_ar': 'filtro de ar do motor', 'filtro_habitaculo': 'filtro de habitáculo',
    'inspecao_distribuicao': 'inspeção da correia de distribuição',
    'distribuicao': 'distribuição', 'bomba_agua': 'bomba de água', 'velas': 'velas de ignição',
    'liquido_travoes': 'líquido dos travões', 'refrigeracao': 'líquido de refrigeração',
    'caixa_auto': 'óleo e filtro da caixa automática', 'caixa_manual': 'óleo da caixa manual',
    'diferenciais': 'óleo dos diferenciais', 'tracao_integral': 'tração integral',
    'egr': 'EGR', 'dpf': 'filtro de partículas', 'scr': 'SCR / AdBlue',
    'bateria_12v': 'bateria auxiliar de 12 V', 'bateria_tracao': 'bateria de tração',
    'pneus': 'pneus', 'revisao': 'revisão periódica', 'embraiagem': 'embraiagem e bimassa',
    'turbo': 'turbo', 'injetores': 'injetores', 'travoes': 'travões', 'suspensao': 'suspensão',
    'eletrico': 'sistema elétrico', 'carregador': 'carregador interno',
    'redutor': 'óleo do redutor', 'arrefecimento_ev': 'sistema de arrefecimento',
    'inversor': 'inversor', 'motor_eletrico': 'motor elétrico', 'bomba_calor': 'bomba de calor',
}


def add_months(stamp, months):
    year, month = divmod(stamp.year * 12 + stamp.month - 1 + months, 12)
    return date(year, month + 1, min(stamp.day, monthrange(year, month + 1)[1]))


def maintenance_forecast(plan, service, mileage, today):
    """Report the next service threshold, using only an unambiguous intervention."""
    stamp, serviced_km = service
    if stamp > today or (mileage is not None and mileage < serviced_km):
        return ''
    due = add_months(stamp, plan['months']) if plan['months'] else None
    due_km = serviced_km + plan['km'] if plan['km'] and mileage is not None else None
    if (due is not None and due <= today) or (due_km is not None and due_km <= mileage):
        return ''
    windows = []
    if due is not None:
        window = next((months for months in (12, 24, 60) if today < due <= add_months(today, months)), None)
        if window:
            windows.append(f'até {window} meses ({due:%d/%m/%Y})')
    if due_km is not None:
        window = next((km for km in (10_000, 25_000, 50_000) if 0 < due_km - mileage <= km), None)
        if window:
            windows.append(f'nos próximos {window:,} km (limiar {due_km:,} km)'.replace(',', ' '))
    return ' ou '.join(windows)


def maintenance_status(plan, latest, first, mileage, today):
    had_service = latest is not None
    since, last_km = latest if had_service else (first, None)
    needs_first = not had_service and (plan['first_months'] is not None or plan['first_km'] is not None)
    months, distance = ((plan['first_months'], plan['first_km']) if needs_first
                        else (plan['months'], plan['km']))
    elapsed = []
    if months and since:
        elapsed.append(today >= add_months(since, months))
    if distance and mileage is not None and (not had_service or last_km is not None):
        if had_service and mileage < last_km:
            return 'Odómetro inferior ao da intervenção · esclarecer a divergência.'
        elapsed.append(mileage - (last_km or 0) >= distance)
    if not had_service:
        if any(elapsed):
            return 'Limiar do plano atingido · confirmar comprovativo de intervenção.'
        return 'Confirmar a última intervenção com fatura ou registo da marca.'
    if any(elapsed):
        return 'Intervalo atingido segundo a última intervenção indicada.'
    if len(elapsed) < sum(bool(limit) for limit in (months, distance)) or not elapsed:
        return 'Indica data e quilometragem da intervenção para avaliar o intervalo.'
    return 'Dentro dos limites do plano segundo a intervenção indicada.'


def checks(fuel, gearbox, maintenance, conflicts, age, km, measured):
    rows = []
    if conflicts:
        rows.append(('Documentação', 'Esclarecer os dados técnicos incompatíveis antes de encomendar peças ou aceitar um orçamento.'))
    if fuel in ('electric', 'hybrid', 'plug-in'):
        rows.append(('Alta tensão', 'Pedir diagnóstico da bateria de tração, isolamento, arrefecimento, inversor e motor elétrico. '
                     + ('Conferir as condições e a data da medição SoH.' if measured else 'Pedir um relatório de SoH com VIN e data.')))
        rows.append(('Equipamento elétrico', 'Testar a bateria de 12 V, AC/DC quando equipados, carregador interno e bomba de calor. Confirmar garantia.'))
    if fuel in ('diesel', 'petrol', 'hybrid', 'plug-in', 'lpg'):
        rows.append(('Motor térmico', 'Verificar arranque a frio, níveis, fugas e documentação do óleo e da distribuição.'))
    if fuel == 'diesel':
        rows.append(('Diesel', 'Pedir inspeção da injeção, turbo, EGR, DPF e SCR, conforme o equipamento.'))
    if gearbox == 'automatic':
        rows.append(('Caixa automática', 'Testar engrenamento a frio e a quente. Confirmar código e manutenção da caixa.'))
    elif gearbox == 'manual':
        rows.append(('Caixa manual', 'Testar embraiagem, engrenamento e ruídos da transmissão.'))
    if age is not None or km is not None:
        basis = ' · '.join(filter(None, (f'{age} anos desde a matrícula' if age is not None else '',
                                         f'{km:,} km associados'.replace(',', ' ') if km is not None else '')))
        rows.append(('Travões, pneus e suspensão', f'{basis}. Conferir desgaste, folgas e datas dos pneus na inspeção.'))
    if not maintenance:
        rows.append(('Histórico de oficina', 'Pedir o plano oficial da versão e faturas datadas com a quilometragem.'))
    return rows
