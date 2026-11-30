import json
import os
import tempfile
import unittest
from datetime import date
from decimal import Decimal as D
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader

import clean_dashboard
import document_specs
import finance_report
import fiscal_pt
import pdf_report


class TaxTables(unittest.TestCase):
    """Reference arithmetic derived independently from the official AT tariff bands."""

    def test_iuc_a_and_diesel_supplement(self):
        # CIUC art. 9: 1995, 1900 cm³ diesel, 22.45 + 3.55.
        self.assertEqual(fiscal_pt.iuc(year=2026, first=date(1995, 1, 1), country='FR',
                                      fuel='diesel', cc=1900), ('Categoria A', D('26.00')))
        # CIUC art. 16(6): 8.80 is below the collection threshold.
        self.assertEqual(fiscal_pt.iuc(year=2026, first=date(1989, 1, 1), country='PT',
                                      fuel='petrol', cc=999)[1], D(0))

    def test_iuc_b_cycles_and_supplements(self):
        inputs = dict(year=2026, first=date(2018, 5, 5), country='PT', fuel='diesel', cc=1600, co2=190)
        self.assertEqual(fiscal_pt.iuc(**inputs, cycle='NEDC')[1], D('363.75'))
        self.assertEqual(fiscal_pt.iuc(**inputs, cycle='WLTP')[1], D('195.65'))

    def test_isv_new_and_used_with_particles(self):
        # Table A: 5.61*1600 - 6194.88 + 65.04*130 - 7360.85 = 3875.47.
        inputs = dict(admission=date(2026, 6, 1), origin='DE', fuel='diesel', cc=1600, co2=130,
                      cycle='WLTP', particles=D('.001'), powertrain='combustion')
        self.assertEqual(fiscal_pt.isv(**inputs, status='new')[1], D('4375.47'))
        first = date(2021, 6, 10)
        self.assertEqual(fiscal_pt.isv(**inputs, status='used', first=first,
                                       dav_deadline=date(2026, 6, 10))[1], D('2494.02'))
        self.assertEqual(fiscal_pt.isv(**inputs, status='used', first=first,
                                       dav_deadline=date(2026, 6, 11))[1], D('2100.23'))
        self.assertEqual(fiscal_pt.isv(**dict(inputs, particles=D('.0009')), status='new')[1], D('3875.47'))

    def test_at_manual_diesel_case_at_2026_rates(self):
        # AT Manual de Procedimentos Simplificado ISV, used EU diesel example:
        # 1500 cm³, 150 g/km (pre-WLTP), 0.006 g/km particles, over five years.
        # Repriced with 2026 Table A/D at exactly five years plus one day:
        # (2220.12 + 7593.58 + 500) * 0.48 = 4950.576.
        item = fiscal_pt.isv(admission=date(2026, 6, 1), origin='FR', status='used',
                             first=date(2021, 6, 10), dav_deadline=date(2026, 6, 11),
                             fuel='diesel', cc=1500, co2=150, cycle='NEDC',
                             particles=D('.006'), powertrain='combustion')
        self.assertEqual(item[1], D('4950.58'))

    def test_historic_plugin_and_minimum(self):
        common = dict(admission=date(2026, 6, 1), origin='ES', fuel='petrol', cc=1600,
                      co2=120, cycle='NEDC', powertrain='plug-in', status='used',
                      first=date(2020, 6, 1), dav_deadline=date(2026, 6, 1))
        self.assertEqual(fiscal_pt.isv(**common, electric_range=25)[1], D('382.13'))
        self.assertEqual(fiscal_pt.isv(**common, electric_range=24)[1], D('1528.50'))
        self.assertEqual(fiscal_pt.isv(admission=date(2026, 6, 1), origin='FR', status='new',
                                       fuel='petrol', cc=998, co2=0, cycle='WLTP',
                                       powertrain='plug-in', electric_range=50)[1], D('100.00'))

    def test_new_plugin_euro_6e_bis_year_boundary(self):
        # 1998 cm³, 70 g/km WLTP: 5001.68; 25% in 2026 = 1250.42.
        inputs = dict(origin='ES', status='new', fuel='petrol', cc=1998, co2=70,
                      cycle='WLTP', powertrain='plug-in', electric_range=50, euro='Euro 6e-bis')
        self.assertEqual(fiscal_pt.isv(**inputs, admission=date(2026, 3, 1))[1], D('1250.42'))
        self.assertEqual(fiscal_pt.isv(**inputs, admission=date(2025, 3, 1))[1], D('5001.68'))
        self.assertEqual(fiscal_pt.isv(**dict(inputs, co2=80), admission=date(2026, 3, 1))[1], D('5006.08'))
        with self.assertRaisesRegex(ValueError, 'tabela oficial'):
            fiscal_pt.isv(**inputs, admission=date(2027, 3, 1))

    def test_electric_and_hybrid(self):
        admission = date(2026, 3, 1)
        self.assertEqual(fiscal_pt.isv(admission=admission, origin='FR', status='new', fuel='electric')[1], D(0))
        self.assertEqual(fiscal_pt.iuc(year=2026, fuel='electric')[1], D(0))
        inputs = dict(admission=admission, origin='FR', status='new', fuel='petrol', cc=1998, co2=45,
                      cycle='WLTP', powertrain='hybrid')
        self.assertEqual(fiscal_pt.isv(**inputs, electric_range=51)[1], D('2994.41'))
        self.assertEqual(fiscal_pt.isv(**inputs, electric_range=50)[1], D('4990.68'))


class FinanceDossier(unittest.TestCase):
    TODAY = date(2026, 6, 10)
    VIN = '1HGCM82633A004352'

    def test_import_totals_projection_and_independent_pdf(self):
        source = f"""VIN: {self.VIN}
Categoria de homologação: M1
País da primeira matrícula: Alemanha
País de proveniência: Alemanha
Condição para ISV: usado
Primeira matrícula: 2021-06-10
Data de introdução no consumo: 2026-06-01
Termo do prazo da DAV: 2026-06-10
Cilindrada: 1600 cm³
Tipo de combustível: diesel
Tipo de propulsão: combustão
Ciclo fiscal CO₂: WLTP
CO₂ WLTP: 130 g/km
Partículas homologadas: 0,001 g/km
Consumo de combustível homologado: 5,4 L/100 km
Preço do combustível: 1,70 €/L
Quilometragem anual: 10000 km
Outras despesas anuais: 400 €
Transporte orçamentado: 600 €
Legalização orçamentada: 200 €
IVA adicional e direitos estimados: 0 €
"""
        specs = document_specs.extract(source, 'VIN', self.VIN)
        docs = document_specs.display([{'event_type': f'Ficha documental: {key}', 'details': value}
                                       for key, value in specs.items()])
        finance = finance_report.build(docs, 'VIN', 8500, (), {'pt_median': 12500}, today=self.TODAY)
        budget = dict(finance['importacao'][1])
        self.assertEqual(budget['Total estimado'], '11 794,02 €')
        self.assertEqual(budget['Diferença · importação menos mediana PT'], '-705,98 €')
        projection = dict(finance['propriedade'][1])
        self.assertIn('19 175,47 €', projection['5 anos'])
        blocks = clean_dashboard.independent_pdf_blocks({}, {'finance': finance}, {})
        export = pdf_report.blocks_text(blocks)
        pdf = pdf_report.render_pdf(self.VIN, export)
        self.assertIn('11 794,02', '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages))

    def test_missing_values_are_not_filled(self):
        report = finance_report.build([], 'VIN', None, (), {}, today=self.TODAY)
        self.assertIn('ISV por apurar', dict(report['isv'][1]))
        self.assertEqual(dict(report['propriedade'][1])['3 anos'], 'Por apurar')
        doc = {'vehicle_class': 'M1', 'previous_country': 'Alemanha', 'import_status': 'novo',
               'fuel': 'Gasolina', 'powertrain': 'Combustão', 'displacement': '1200 cm³', 'co2': '125 g/km'}
        _, scenarios, _, isv, _, _ = finance_report.taxes(doc, self.TODAY, 'VIN')
        self.assertIsNone(isv)
        self.assertTrue(any('NEDC' in label for label, _ in scenarios))
        self.assertTrue(any('WLTP' in label for label, _ in scenarios))

    def test_catalogues_require_exact_homologation_and_agreement(self):
        doc = dict(make='Renault', model='Zoe', approval='e2*2007/46*0123*01', variant_version='AA/BB/CC',
                   fuel='Elétrico', electric_tariff='0.25 €/kWh')
        with tempfile.TemporaryDirectory() as tmp:
            paths = {f'CARBOT_{source}_CATALOGUE': str(Path(tmp, source)) for source in ('ADEME', 'IDAE')}
            with patch.dict(os.environ, paths):
                for source, amount in [('ADEME', 18), ('IDAE', 19)]:
                    Path(paths[f'CARBOT_{source}_CATALOGUE']).write_text(json.dumps({
                        'source': source, 'schema_version': 1, 'license': 'test fixture',
                        'published_on': self.TODAY.isoformat(),
                        'vehicles': [dict(doc, cycle='WLTP', consumption=amount)],
                    }))
                with patch.dict(os.environ, {'CARBOT_IDAE_CATALOGUE': ''}):
                    self.assertEqual(finance_report.energy(doc, self.TODAY)[1], D(675))
                    self.assertIsNone(finance_report.energy(dict(doc, variant_version='AA/BB/CT'), self.TODAY)[1])
                self.assertIsNone(finance_report.energy(doc, self.TODAY)[1])
