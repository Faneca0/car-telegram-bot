from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import clean_dashboard
import database
import history_sources
import investigation_pt
import query_changes


class QueryUpdates(TestCase):
    def test_persistent_baseline_and_failed_query(self):
        with TemporaryDirectory() as directory, patch.object(database, 'DB_NAME', str(Path(directory) / 'test.db')):
            database.init_db()
            database.upsert_vehicle('key', {})
            photo = {'status': 'ok', 'photos': [{'data': b'first'}], 'listings': [
                dict(sources=[('OLX', 'https://olx.pt/d/anuncio/moto1')], price=5000, km=21000, date='2025-01-01')
            ]}
            self.assertEqual(query_changes.checkpoint('key', query_changes.snapshot(photo, {})), [])
            self.assertEqual(query_changes.checkpoint('key', query_changes.snapshot({'status': 'partial'}, {})), [])
            photo['listings'][0].update(price=4900, km=23000)
            photo['listings'][0]['sources'].append(('Standvirtual', 'https://standvirtual.com/motos/anuncio/moto1'))
            photo['photos'].append({'data': b'second'})
            current = query_changes.snapshot(photo, {})
            changes = dict(query_changes.checkpoint('key', current))
            self.assertIn('5 000 → 4 900 €', changes['Preço anunciado alterado'])
            self.assertIn('21 000 → 23 000 km', changes['Nova leitura anunciada'])
            self.assertEqual(changes['Fotografias públicas novas'], '1')
            self.assertEqual(query_changes.checkpoint('key', current), [])
            blocks = clean_dashboard.independent_pdf_blocks({}, {'query_changes': list(changes.items())}, {})
            self.assertTrue(any(block['title'] == 'Desde a última consulta' for block in blocks))

    def test_same_ad_retains_observed_span_across_successive_queries(self):
        def capture(stamp, price, km, status='ok'):
            return query_changes.snapshot({'status': status, 'consulted': stamp, 'listings': [
                {'sources': [('OLX', 'https://olx.pt/d/anuncio/moto1')], 'price': price,
                 'km': km, 'date': '2024-06-01', 'source': 'OLX'},
            ]}, {})

        _, first = query_changes.advance({}, capture('2024-07-01', 5000, 25000))
        self.assertEqual(query_changes.advance(first, capture('2024-07-11', 4000, 10000, 'partial')), ([], first))
        _, second = query_changes.advance(first, capture('2024-08-01', 5000, 25000))
        rows, _ = query_changes.advance(second, capture('2024-09-01', 4500, 21000))
        findings = dict(rows)
        self.assertIn('62 dias entre observações', findings['Anúncio reencontrado'])
        self.assertIn('-10,0%', findings['Preço anunciado alterado'])
        self.assertIn('25 000 → 21 000 km', findings['Odómetro anunciado desceu'])
        self.assertEqual(query_changes.advance(second, capture('2024-08-01', 5000, 25000))[0], [])

    def test_motorcycle_features_remain_advertised(self):
        entry = {'url': 'https://standvirtual.com/motos/anuncio/pcx',
                 'content': 'Matrícula: AB-12-CD\nTipo de veículo: Moto\nVersão: PCX 125 ABS\n'
                            'ABS: De série\nCilindrada: 125 cc\nPotência: 9 kW\nCaixa: Automática'}
        evidence = investigation_pt.extract([{'results': [entry]}], 'AB-12-CD')
        self.assertEqual(evidence['abs'], ['De série'])
        self.assertEqual(evidence['version'], ['PCX 125 ABS'])
        self.assertEqual(evidence['transmission'], ['Automática'])
        self.assertEqual(evidence['power_kw'], [9])

    def test_recalls_use_explicit_build_windows_and_generation(self):
        rows = [
            dict(numero_fiche='1', marque_produit='Honda', modeles_ou_references='PCX',
                 motif_rappel='Frein arrière', identification_produits='Dates de production : du 01/02/2021 au 28/02/2021'),
            dict(numero_fiche='2', marque_produit='Honda', modeles_ou_references='PCX',
                 motif_rappel='Frein arrière', identification_produits='Période de fabrication : 2023-01-01 au 2023-09-01'),
            dict(numero_fiche='3', marque_produit='Honda', modeles_ou_references='PCX génération: KF',
                 motif_rappel='Frein arrière', identification_produits='Vente du 1/1/2025 au 1/7/2025'),
            dict(numero_fiche='4', marque_produit='Honda', modeles_ou_references='PCX',
                 motif_rappel='Frein arrière', identification_produits='Vente du 1/1/2025 au 1/7/2025'),
        ]
        with TemporaryDirectory() as directory:
            file = Path(directory) / 'recalls.json'
            file.write_text(json.dumps({'downloaded': date.today().isoformat(), 'records': rows}))
            with patch.object(history_sources, 'catalogue_path', return_value=file):
                actual = history_sources.recall_candidates('Honda','PCX',production_date='2021-02-06',generation='JK')
                self.assertEqual([row['id'] for row in actual['records']], ['1','4'])
                self.assertEqual(actual['period_matches'], 1)
                self.assertEqual(actual['excluded'], 2)
                registration = history_sources.recall_candidates('Honda','PCX',first_registration='2022-01-01')
                self.assertEqual([row['id'] for row in registration['records']], ['1','3','4'])
                self.assertEqual(registration['period_matches'], 0)

    def test_explicit_salvage_declaration_can_be_found_without_price_or_mileage(self):
        import listing_history
        url = 'https://www.olx.pt/d/anuncio/viatura-sinistrada'
        for status, expected in [('Estado do veículo: Sinistrado', 'sinistrado'),
                                 ('Perda total: Sim', 'perda total')]:
            payload = {'results': [{'url': url, 'content': 'Matrícula: AB-12-CD\n' + status}]}
            rows = listing_history.extract([payload], 'AB-12-CD')
            self.assertEqual(rows[0]['damage'], expected)
        for text in ('Estado: Salvado\nSem sinistros', 'Exemplo\nEstado: Salvado',
                     'Matrícula: XX-11-QQ\nEstado: Salvado'):
            payload = {'results': [{'url': url, 'content': 'Matrícula: AB-12-CD\n' + text}]}
            self.assertEqual(listing_history.extract([payload], 'AB-12-CD'), [])

    def test_loss_and_damage_are_preserved_together(self):
        import evidence_report
        import listing_history
        url = 'https://www.olx.pt/d/anuncio/viatura-sinistrada'
        base = 'Matrícula: AB-12-CD\nDano principal: Frontal\nPerda total: Sim'
        for extra, expected in [('', True), ('\nPerda total: Não', False)]:
            payload = {'results': [{'url': url, 'content': base + extra}]}
            rows = listing_history.extract([payload], 'AB-12-CD')
            self.assertEqual(rows[0]['damage'], 'frontal')
            self.assertEqual(rows[0].get('loss') == 'perda total', expected)
            review = evidence_report.assessment({}, {}, {'status': 'ok', 'listings': rows})
            self.assertEqual('perda total' in str(review['accident_history']), expected)
