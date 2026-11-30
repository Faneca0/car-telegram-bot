"""Regime geral dos ligeiros de passageiros. Tabelas da AT, em euros."""
from calendar import monthrange
from datetime import date
from decimal import Decimal as D, ROUND_HALF_UP

AT = 'https://info.portaldasfinancas.gov.pt/pt/'
CIUC = AT + 'informacao_fiscal/codigos_tributarios/Cod_download/Documents/IUC.pdf'
AT_2025 = AT + 'apoio_contribuinte/Folhetos_informativos/Documents/SFP-Taxas-2025.pdf'
ADUANA = 'https://info-aduaneiro.portaldasfinancas.gov.pt/pt/'
CISV_A = ADUANA + 'informacao_aduaneira/Veiculos/regularizacao/Pages/faq-isv-06.aspx'
CISV_D = ADUANA + 'informacao_aduaneira/Veiculos/regularizacao/Pages/faq-isv-07.aspx'
OE_2026 = ADUANA + 'legislacao_aduaneira/oficios_circulados_doclib/Documents/Oficio-Circulado-25099-2026.pdf'

IUC_A = ('19.90 12.55 8.80', '39.95 22.45 12.55', '62.40 34.87 17.49',
         '158.31 83.49 36.09', '287.49 156.54 79.72', '512.23 263.11 120.90')
DIESEL_A = ('3.14 1.98 1.39', '6.31 3.55 1.98', '9.86 5.51 2.76', '25.01 13.19 5.70')
IUC_B = ('31.77 63.74 127.35 435.84', '65.15 97.63 212.04 363.25',
         '0 0 31.77 63.74', '5.02 10.07 20.12 68.85')
IUC_CO2 = {'NEDC': (120, 180, 250), 'WLTP': (140, 205, 260)}
ISV_CC = ((1000, '1.09', '849.03'), (1250, '1.18', '850.69'), (None, '5.61', '6194.88'))
ISV_CO2 = {
    ('NEDC', 'petrol'): (
        (99, '4.62', '427.00'), (115, '8.09', '750.99'), (145, '52.56', '5903.94'),
        (175, '61.24', '7140.17'), (195, '155.97', '23627.27'), (None, '205.65', '33390.12'),
    ),
    ('NEDC', 'diesel'): (
        (79, '5.78', '439.04'), (95, '23.45', '1848.58'), (120, '79.22', '7195.63'),
        (140, '175.73', '18924.92'), (160, '195.43', '21720.92'), (None, '268.42', '33447.90'),
    ),
    ('WLTP', 'petrol'): (
        (110, '0.44', '43.02'), (115, '1.10', '115.80'), (120, '1.38', '147.79'),
        (130, '5.27', '619.17'), (145, '6.38', '762.73'), (175, '41.54', '5819.56'),
        (195, '51.38', '7247.39'), (235, '193.01', '34190.52'), (None, '233.81', '41910.96'),
    ),
    ('WLTP', 'diesel'): (
        (110, '1.72', '11.50'), (120, '18.96', '1906.19'), (140, '65.04', '7360.85'),
        (150, '127.40', '16080.57'), (160, '160.81', '21176.06'), (170, '221.69', '29227.38'),
        (190, '274.08', '36987.98'), (None, '282.35', '38271.32'),
    ),
}
ISV_AGE = (10, 20, 28, 35, 43, 52, 60, 65, 70, 75, 80)
# The AT published identical tariff bands for these two years. Art. 8 differs.
TABLES = {
    2025: (IUC_A, DIESEL_A, IUC_B, ISV_CC, ISV_CO2, ISV_AGE, (AT_2025,)),
    2026: (IUC_A, DIESEL_A, IUC_B, ISV_CC, ISV_CO2, ISV_AGE, (CIUC, CISV_A, CISV_D, OE_2026)),
}
EU = frozenset('AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE'.split())
IUC_COUNTRIES = EU | {'IS', 'LI', 'NO'}
FUELS = {'petrol', 'diesel', 'lpg'}


def cents(value):
    return value.quantize(D('.01'), rounding=ROUND_HALF_UP)


def band(value, limits):
    return sum(value > upper for upper in limits)


def required(condition, label):
    if not condition:
        raise ValueError(label)


def iuc(*, year, first=None, country=None, fuel=None, cc=None, co2=None, cycle=None):
    required(year in TABLES, 'tabela oficial para o ano fiscal')
    if fuel == 'electric':
        return 'Isenção · CIUC art. 5.º', D(0)
    required(country in IUC_COUNTRIES, 'país da primeira matrícula (PT/UE/EEE)')
    required(isinstance(first, date) and date(1981, 1, 1) <= first <= date(year, 12, 31),
             'data da primeira matrícula aplicável ao ano fiscal')
    required(fuel in FUELS, 'combustível do motor térmico')
    required(cc is not None and 0 < cc <= 30000 and cc % 1 == 0, 'cilindrada em cm³')
    table_a, diesel_a, table_b, *_ = TABLES[year]
    if first < date(2007, 7, 1):
        column = 0 if first.year > 1995 else 1 if first.year >= 1990 else 2
        row = band(cc, (1000, 1300, 1750, 2600, 3500) if fuel == 'petrol' else (1500, 2000, 3000))
        total = D(table_a[row].split()[column])
        if fuel == 'diesel':
            total += D(diesel_a[row].split()[column])
        return 'Categoria A', cents(total) if total >= 10 else D(0)
    required(cycle in IUC_CO2, 'ciclo de ensaio NEDC/WLTP')
    required(co2 is not None and 0 <= co2 <= 1000 and co2 % 1 == 0, 'CO₂ homologado em g/km')
    displacement, emissions, additional, diesel = (tuple(map(D, row.split())) for row in table_b)
    cc_band = band(cc, (1250, 1750, 2500))
    env_band = band(co2, IUC_CO2[cycle])
    coeff = D({2007: '1', 2008: '1.05', 2009: '1.10'}.get(first.year, '1.15'))
    total = displacement[cc_band] + emissions[env_band]
    if first > date(2017, 1, 1):
        total += additional[env_band]
    return 'Categoria B', cents(total * coeff + (diesel[cc_band] if fuel == 'diesel' else 0))


def linear(value, table):
    for limit, rate, deduction in table:
        if limit is None or value <= limit:
            return value * D(rate) - D(deduction)


def age_reduction(first, dav_deadline, reductions):
    # A whole anniversary still falls in the bracket ending at that age.
    for years, reduction in enumerate(reductions[:-1], 1):
        year = first.year + years
        anniversary = date(year, first.month, min(first.day, monthrange(year, first.month)[1]))
        if dav_deadline <= anniversary:
            return reduction
    return reductions[-1]


def isv(*, admission, origin=None, status=None, first=None, fuel=None, cc=None, co2=None,
        cycle=None, particles=None, powertrain=None, electric_range=None, euro=None, dav_deadline=None):
    year = admission.year
    required(year in TABLES, 'tabela oficial para o ano fiscal')
    required(origin in EU - {'PT'}, 'Estado-Membro da UE de proveniência')
    required(status in ('new', 'used'), 'veículo novo sem matrícula definitiva ou usado com matrícula definitiva UE')
    if status == 'used':
        required(isinstance(first, date) and first <= admission, 'data da primeira matrícula definitiva UE')
    if fuel == 'electric':
        return 'Exclusão · CISV art. 2.º', D(0)
    if status == 'used':
        required(isinstance(dav_deadline, date) and dav_deadline >= first, 'termo do prazo para apresentar a DAV')
    required(fuel in FUELS, 'combustível do motor térmico')
    required(cc is not None and 0 < cc <= 30000 and cc % 1 == 0, 'cilindrada em cm³')
    required(cycle in IUC_CO2, 'ciclo de ensaio NEDC/WLTP')
    required(co2 is not None and 0 <= co2 <= 1000 and co2 % 1 == 0, 'CO₂ homologado em g/km')
    required(powertrain in ('combustion', 'hybrid', 'plug-in'), 'tipo de propulsão')
    _, _, _, cc_table, env_table, reductions, _ = TABLES[year]
    thermal = 'petrol' if fuel == 'lpg' else fuel
    extra = 0
    if thermal == 'diesel':
        required(particles == 'undocumented' or particles is not None and 0 <= particles <= 10,
                 'partículas em g/km ou confirmação de ausência de prova de valor inferior a 0,001')
        extra = 500 if particles == 'undocumented' or particles >= D('.001') else 0
    fraction = D(1)
    if powertrain == 'hybrid' and co2 < 50:
        required(electric_range is not None, 'autonomia em modo elétrico')
        if electric_range > 50:
            fraction = D('.60')
    elif powertrain == 'plug-in':
        historic = status == 'used' and date(2015, 1, 1) <= first <= date(2020, 12, 31)
        if historic or co2 < (80 if year == 2026 else 50):
            required(electric_range is not None, 'autonomia em modo elétrico')
            if historic and electric_range >= 25 or electric_range >= 50 and co2 < 50:
                fraction = D('.25')
            elif year == 2026 and electric_range >= 50 and co2 < 80:
                required(euro is not None, 'norma de homologação Euro 6e-bis ou outra norma confirmada')
                if euro.casefold() == 'euro 6e-bis':
                    fraction = D('.25')
    reduction = age_reduction(first, dav_deadline, reductions) if status == 'used' else 0
    base = linear(cc, cc_table) + linear(co2, env_table[cycle, thermal])
    total = (base * fraction + extra) * (100 - reduction) / 100
    return f'Tabela A · {fraction * 100:g}% · redução por idade {reduction}%', cents(max(D(100), total))
