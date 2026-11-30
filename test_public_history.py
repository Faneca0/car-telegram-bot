import unittest
import clean_dashboard
import investigation_pt
import listing_history
import pdf_report

PLATE = 'AB-12-CD'
VIN = '1HGCM82633A004352'


class PublicHistory(unittest.TestCase):
    def test_motorcycle_specs_and_damage_are_advertised(self):
        text = ('Matrícula: AB-12-CD\nMarca: Honda\nModelo: PCX 125\nTipo de veículo: Motociclo\n'
                'Cilindrada: 125 cc\nQuilometragem: 19 001 km\nDano principal: lateral')
        payload = {'results': [{'url': 'https://www.standvirtual.com/motos/anuncio/teste', 'content': text}]}
        specs = investigation_pt.extract([payload], PLATE)
        self.assertEqual(specs['engine_size'], [125])
        self.assertEqual(specs['vehicle_type'], ['Motociclo'])
        self.assertEqual(specs['model'], ['PCX 125'])
        rows = listing_history.extract([payload], PLATE)
        self.assertEqual(rows[0]['km'], 19001)
        self.assertEqual(rows[0]['damage'], 'lateral')
        blocks = clean_dashboard.independent_pdf_blocks({}, {}, {'status': 'ok', 'listings': rows,
                                                                  'technical_evidence': specs})
        export = pdf_report.blocks_text(blocks)
        self.assertIn('Danos declarados em anúncios', export)
        self.assertIn('Motociclo', export)
        payload['results'][0]['content'] = text + '\nSem danos.'
        self.assertNotIn('damage', listing_history.extract([payload], PLATE)[0])

    def test_vin_sources_are_distinct_portals(self):
        text = f'Matrícula: {PLATE}; VIN: {VIN}'
        a = {'url': 'https://www.standvirtual.com/motos/anuncio/a', 'content': text}
        b = {'url': 'https://www.olx.pt/d/anuncio/b', 'content': text}
        for entries, expected in [([a, a], None), ([a, b], VIN)]:
            sources = investigation_pt.public_vin_sources([{'results': entries}], PLATE)
            photo_data = {'status': 'ok', 'public_vins': sorted(sources), 'public_vin_sources': sources}
            self.assertEqual(investigation_pt.resolve_public_vin(photo_data, None), (expected, False))
