"""Technical evidence and deterministic restrictions for a single vehicle query."""
from dataclasses import dataclass

from eu_market import normalized


@dataclass(frozen=True)
class FieldEvidence:
    value: str | int | float
    unit: str | None
    source: str
    observed_on: str | None
    kind: str
    identity: str
    confirmation: str
    local_use: bool
    external_use: bool
    storage: bool
    export: bool
    derived_from: tuple[str, ...] = ()


class VehicleEvidence:
    UNITS = {'engine_size': 'cm³', 'power_kw': 'kW', 'battery_kwh': 'kWh'}
    PUBLIC_FIELDS = frozenset(('make', 'model', 'fuel', 'engine_size', 'power_kw',
                               'version', 'battery_kwh', 'model_year'))

    def __init__(self, identity):
        self.identity = identity
        self.fields = {}

    def add(self, data, *, source, kind, confirmation, observed_on=None, protected=False):
        for key, value in data.items():
            if type(value) not in (str, int, float) or not str(value).strip():
                continue
            if key not in self.fields:
                self.fields[key] = FieldEvidence(value, self.UNITS.get(key), source, observed_on,
                                                  kind, self.identity, confirmation,
                                                  True, False, False, not protected, (source,))

    def exportable(self):
        return {key: item.value for key, item in self.fields.items() if item.local_use and item.export}

    @classmethod
    def technical(cls, identifier, decoded, photos, profile):
        evidence = cls(identifier)
        evidence.add(decoded, source='NHTSA vPIC', kind='decoder', confirmation='indicativa')
        advertised = (photos.get('technical_evidence') or {}) if photos.get('status') in ('ok', 'partial') else {}
        public = {key: values[0] for key, values in advertised.items()
                  if key in cls.PUBLIC_FIELDS and len(values) == 1}
        coherent = all(not decoded.get(key) or not public.get(key)
                       or normalized(decoded[key]) == normalized(public[key]) for key in ('make', 'model'))
        if coherent:
            evidence.add(public, source='Anúncio público associado por matrícula', kind='listing',
                         confirmation='declarada', observed_on=photos.get('consulted'))
        evidence.add({key: profile[key] for key in ('make', 'model') if key in profile},
                     source='Declaração do utilizador', kind='profile', confirmation='declarada')
        return evidence
