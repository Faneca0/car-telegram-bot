import unittest
from io import BytesIO

from pypdf import PdfReader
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
        distinct = dict(b, content=text + '\nSegundo proprietário. Moto usada apenas em deslocações urbanas.')
        for entries, expected in [([a, a], None), ([a, b], None), ([a, distinct], VIN)]:
            sources = investigation_pt.public_vin_sources([{'results': entries}], PLATE)
            photo_data = {'status': 'ok', 'public_vins': sorted(sources), 'public_vin_sources': sources}
            self.assertEqual(investigation_pt.resolve_public_vin(photo_data, None), (expected, False))

    def test_mirrors_keep_source_links_and_dated_observations(self):
        text = 'Matrícula: AB-12-CD\nQuilometragem: 19 001 km\nPublicado em: 2025-01-10\nDano principal: lateral'
        first = {'url': 'https://www.standvirtual.com/motos/anuncio/a?tracking=1', 'content': text,
                 'images': ['https://cdn.example.net/moto.jpg?size=500']}
        copy = {'url': 'https://www.olx.pt/d/anuncio/b', 'content': text,
                'images': ['https://cdn.example.net/moto.jpg?size=1000']}
        listings = listing_history.extract([{'results': [first, copy]}], PLATE)
        self.assertEqual(len(listings), 1)
        photos = {'status': 'ok', 'listings': listings}
        links = clean_dashboard.public_links(photos, {})
        self.assertEqual(len(links), 2)
        self.assertTrue(all(label.startswith('Anúncio PT 1') and '?' not in url for label, url in links))
        export = pdf_report.blocks_text(clean_dashboard.independent_pdf_blocks({}, {}, photos))
        self.assertIn('19 001 km', export)
        self.assertIn('https://olx.pt/d/anuncio/b', export)
        pdf = PdfReader(BytesIO(pdf_report.render_pdf(PLATE, export)))
        links_in_pdf = [ref.get_object().get('/A', {}).get('/URI') for page in pdf.pages
                        for ref in page.get('/Annots', ())]
        self.assertIn('https://olx.pt/d/anuncio/b', links_in_pdf)
        changed = dict(copy, content=text.replace('19 001', '23 000').replace('2025-01-10', '2025-02-10'))
        self.assertEqual(len(listing_history.extract([{'results': [first, changed]}], PLATE)), 2)

    def test_shared_photo_does_not_corroborate_vin(self):
        image = 'https://cdn.example.net/moto.jpg'
        a = {'url': 'https://standvirtual.com/motos/anuncio/a', 'images': [image],
             'content': f'Matrícula: {PLATE}; VIN: {VIN}\nDescrição do primeiro portal.'}
        b = {'url': 'https://olx.pt/d/anuncio/b', 'images': [image + '?size=100'],
             'content': f'Matrícula: {PLATE}; VIN: {VIN}\nTexto diferente no segundo portal.'}
        self.assertEqual(len(investigation_pt.public_vin_sources([{'results': [a, b]}], PLATE)[VIN]), 1)
