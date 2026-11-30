from datetime import date
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

import clean_dashboard
import document_specs
import electric_profile
import mechanical_report
import pdf_report
import research_plan


class RoadmapIntegration(TestCase):
    def test_manufacturer_charging_reference_needs_capacity_and_electric_fuel(self):
        model = {'make': 'Renault', 'model': 'Scenic E-Tech elétrico', 'fuel': 'Elétrico', 'battery_kwh': 87}
        self.assertIn('28 min', electric_profile.manufacturer_reference(model, {})[1])
        self.assertIsNone(electric_profile.manufacturer_reference(dict(model, battery_kwh=None), {}))
        self.assertIsNone(electric_profile.manufacturer_reference(dict(model, fuel='Híbrido plug-in'), {}))
        self.assertEqual(electric_profile.charging_rows({'battery_gross': '60 kWh', 'charge_dc': '130 kW'}), [])
        rows = dict(electric_profile.charging_rows({'battery_usable': '60 kWh', 'charge_dc': '120 kW'}, Decimal('.25')))
        self.assertIn('18 min', rows['DC · mínimo teórico'])
        self.assertEqual(rows['Custo teórico · 20% a 80%'], '9,00 €')

    def test_real_safety_gate_motorcycle_campaign_uses_date_and_exports_source(self):
        identity = {'make': 'Yamaha', 'model': 'MT-07'}
        field = document_specs.FIELDS['production_date'][0]
        report = mechanical_report.build([(field, '2024-01-01')], identity, [], today=date(2026, 11, 30))
        exported = pdf_report.blocks_text(clean_dashboard.independent_pdf_blocks({}, {'mechanical': report}, {}))
        self.assertIn('MOD270', exported)
        self.assertIn('10093749', exported)
        excluded = mechanical_report.build([(field, '2025-01-01')], identity, [], today=date(2026, 11, 30))
        self.assertNotIn('MOD270', repr(excluded))

    def test_ollama_only_receives_gap_labels(self):
        with patch.dict('os.environ', {'CARBOT_RESEARCH_OLLAMA': '1'}), patch.object(
                research_plan, 'ask_local', return_value='["PT","FR","DE","BE","ES"]') as model:
            research_plan.plan(evidence=[{'km': 12345, 'url': 'https://example.invalid/private'}])
        data = model.call_args.args[1]
        self.assertEqual(data['cobertura_em_falta'], ['danos declarados', 'preço anunciado'])
        self.assertNotIn('12345', repr(data))
        self.assertNotIn('example.invalid', repr(data))
