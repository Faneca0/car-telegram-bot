import unittest
from datetime import date

import analyzer
import clean_dashboard
import document_specs
import evidence_report
import pdf_report
import portugal_history

VIN = '1HGCM82633A004352'


class EvidenceIntegration(unittest.TestCase):
    def test_document_market_inputs_preserve_provenance(self):
        stamp = date.today().isoformat()
        text = f'E: {VIN}\nD.1: Honda\nD.3: Accord\nP.3: Gasolina\nP.1: 1997 cm³\nB: 2020-01-02'
        fields = document_specs.extract(text, 'VIN', VIN)
        history = {'document_specs': document_specs.display([
            {'event_type': 'Ficha documental: ' + key, 'details': value} for key, value in fields.items()
        ])}
        analysis = analyzer.analyze_detailed([{'vin': VIN, 'date': stamp, 'mileage': 72000}],
                                             expected_vin=VIN)
        spec, note = evidence_report.market_input(
            {'make': 'Fornecedor', 'fuel': 'diesel', 'year': 2010},
            analysis, history, profile_key='declared',
        )
        self.assertEqual(spec, {'make': 'Honda', 'model': 'Accord', 'fuel': 'Gasolina',
                                'year': 2020, 'km': 72000, 'engine_size': 1997})
        self.assertIn('ano da primeira matrícula', note)
        self.assertEqual(evidence_report.market_input(
            {}, analysis, dict(history, identity_conflict=True), profile_key='declared',
        ), ({}, ''))

    def test_equal_odometer_candidates_kept_for_cross_source_pdf(self):
        events = [{'date': '2025-02-04', 'mileage': 64300, 'source': label,
                   'source_hash': label, 'vin': VIN, 'method': 'pdf_text'}
                  for label in ('Car-Pass', 'DEKRA')]
        analysis = analyzer.analyze_detailed(events, expected_vin=VIN)
        self.assertEqual(len(analysis['timeline']), 1)
        self.assertEqual(len(analysis['odometer_evidence']), 2)
        blocks = clean_dashboard.independent_pdf_blocks(analysis, {}, {})
        rendered = pdf_report.blocks_text(blocks)
        self.assertIn('Cruzamento da quilometragem', rendered)
        self.assertIn('Coincidência documental', rendered)
        self.assertIn('Car-Pass, DEKRA', rendered)

    def test_latest_inspection_and_advertised_mileage_stay_separate_in_pdf(self):
        analysis = {'odometer_evidence': [
            {'date': '2024-02-04', 'mileage': 64300, 'source': portugal_history.SOURCE,
             'method': 'pdf_text', 'identity_matched': True},
            {'date': '2025-04-10', 'mileage': 99000, 'source': 'Utilizador',
             'method': 'manual', 'identity_matched': True},
        ]}
        photos = {'status': 'partial', 'listings': [
            {'date': '2025-04-02', 'km': 70000, 'source': 'OLX'},
        ]}
        blocks = clean_dashboard.independent_pdf_blocks(analysis, {}, photos)
        section = next(block for block in blocks if block['title'] == 'Cruzamento da quilometragem')
        self.assertEqual(dict(section['rows']), {
            'Última leitura documental': '04/02/2024 · 64 300 km · ' + portugal_history.SOURCE,
            'Último valor anunciado': '02/04/2025 · 70 000 km · OLX',
        })
        text = pdf_report.blocks_text(blocks)
        self.assertIn('Última leitura documental', text)
        self.assertIn('Último valor anunciado', text)
        self.assertIn('Pesquisa pública parcial', text)
        conflict = clean_dashboard.independent_pdf_blocks(analysis, {'identity_conflict': True}, photos)
        self.assertFalse(any(block['title'] == section['title'] for block in conflict))

    def test_european_results_are_present_in_independent_export(self):
        history = {'european_market': {
            'rows': [('França', 'Mín. 9 000 € · Mediana 10 000 € · Máx. 11 000 € · 5 anúncios')],
            'note': 'Catálogo autorizado · CC BY 4.0',
        }}
        text = pdf_report.blocks_text(clean_dashboard.independent_pdf_blocks({}, history, {}))
        self.assertIn('Comparáveis europeus · anúncios', text)
        self.assertIn('França', text)
        self.assertIn('CC BY 4.0', text)
