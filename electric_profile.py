"""Explicit EV estimates based on matched, independent technical evidence."""
from decimal import Decimal as D, ROUND_CEILING

from finance_report import quantity
from portugal_costs import money


def charging_rows(doc, tariff=None):
    capacity = quantity(doc.get('battery_usable'))
    if capacity is None or capacity <= 0:
        return []
    energy = capacity * D('.60')
    rows = [('Energia na bateria · 20% a 80%', f'{energy.quantize(D(".1")):f} kWh')]
    for field, label in (('charge_ac', 'AC'), ('charge_dc', 'DC')):
        power = quantity(doc.get(field))
        if power and power > 0:
            duration = (energy * 60 / power).to_integral_value(rounding=ROUND_CEILING)
            rows.append((f'{label} · mínimo teórico', f'{duration} min a {power.normalize():f} kW constantes'))
    if tariff is not None:
        rows.append(('Custo teórico · 20% a 80%', money(energy * tariff)))
    return rows

RENAULT_CHARGING = 'https://www.renault.pt/e-tech-eletrico/carregamento.html'
# Published by Renault Portugal, consulted 2026-11-30. DC charge point
# rating and charge band are required to interpret the time.
RENAULT_DC = {
    ('megane e tech', 60): (130, 32),
    ('scenic e tech', 60): (165, 24),
    ('scenic e tech', 87): (150, 28),
}


def manufacturer_reference(fields, doc):
    from eu_market import FUEL_CODES, normalized
    make = normalized(doc.get('make') or fields.get('make'))
    fuel = FUEL_CODES.get(normalized(doc.get('fuel') or fields.get('fuel')))
    model = normalized(doc.get('model') or fields.get('model'))
    model = model.removesuffix(' eletrico').removesuffix(' electric')
    if make != 'renault' or fuel != 'electric':
        return None
    # A capacity in a decoder or advertisement can suggest a version.
    # It is never used as an estimate of usable battery energy.
    capacity = quantity(doc.get('battery_usable') or fields.get('battery_kwh'))
    reference = RENAULT_DC.get((model, capacity))
    if reference:
        power, duration = reference
        return ('Renault Portugal · DC 15% a 80%',
                f'{duration} min publicados · posto de pelo menos {power} kW · versão de {capacity:g} kWh a confirmar.')
    return None
