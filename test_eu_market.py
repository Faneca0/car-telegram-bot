import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import eu_market

TODAY = date(2026, 11, 29)
QUERY = {'make': 'Renault', 'model': 'Mégane', 'fuel': 'diesel',
         'year': 2020, 'km': 85000, 'engine_code': 'K9K', 'engine_size': 1461, 'version': 'Intens'}


class MarketCatalogue(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'market.json'

    def listing(self, index, **updates):
        return {
            **QUERY, 'source_id': 'source-a', 'advert_id': str(index), 'country': 'DE',
            'observed_on': '2026-11-01', 'kind': 'asking_price',
            'price_eur': 10_000 + index * 1000, **updates,
        }

    def write(self, listings, **updates):
        self.path.write_text(json.dumps({
            'schema_version': 1, 'published_on': '2026-11-02',
            'source': 'Catálogo autorizado', 'license': 'CC-BY-4.0',
            'listings': listings, **updates,
        }), encoding='utf-8')

    def report(self, vehicle=QUERY):
        return eu_market.compare(vehicle, path=self.path, today=TODAY)

    def test_distinct_comparables_and_quality_filters(self):
        valid = [self.listing(i, model='Megane', fuel='gasóleo') for i in range(5)]
        mixed = [
            self.listing(5, kind='auction_result', price_eur=1),
            self.listing(6, fuel='gasolina'),
            self.listing(7, km=200_000),
            self.listing(8, year=2023),
            self.listing(9, engine_size=1600),
            self.listing(10, version='Business'),
            self.listing(11, engine_code='K4M'),
            self.listing(12, observed_on='2026-07-01'),
            self.listing(13, observed_on='2026-12-01'),
            self.listing(14, country='FR'),
            self.listing(15, country=[]),
        ]
        self.write(valid + mixed)
        result = self.report()
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['rows'], [
            ('Alemanha', 'Mín. 10 000 € · Q1 11 000 € · Mediana 12 000 € · Q3 13 000 € · Máx. 14 000 € · 5 anúncios distintos na fonte'),
        ])
        self.assertIn('CC-BY-4.0', result['note'])
        self.assertIn('02/11/2026', result['note'])

    def test_asking_price_uses_portuguese_sample_only(self):
        self.write([self.listing(i, country='PT') for i in range(5)])
        result = eu_market.compare(QUERY, path=self.path, today=TODAY, asking_price='15000')
        self.assertIn('acima do quartil superior', dict(result['rows'])['Preço pedido · Portugal'])
        self.assertIn('25,0%', dict(result['rows'])['Preço pedido · Portugal'])

    def test_duplicates_conflicts_and_latest_do_not_inflate_sample(self):
        listings = [self.listing(i) for i in range(5)]
        self.write(listings + [self.listing(0)] * 20 + [self.listing(3, price_eur=99999)])
        self.assertEqual(self.report()['status'], 'insufficient_comparables')
        self.write(listings + [self.listing(0, price_eur=25000, observed_on='2026-11-02')])
        self.assertIn('Máx. 25 000 €', self.report()['rows'][0][1])
        self.write(listings + [self.listing(0, fuel='gasolina', observed_on='2026-11-02')])
        self.assertEqual(self.report()['status'], 'insufficient_comparables')

    def test_canonical_duplicate_only_when_catalogue_explicitly_links_ads(self):
        regular = [self.listing(i) for i in range(4)]
        original = self.listing(4, canonical_advert_id='shared')
        mirror = self.listing(80, source_id='mirror', canonical_advert_id='shared',
                              price_eur=14000)
        self.write(regular + [original, mirror])
        self.assertIn('5 anúncios distintos', self.report()['rows'][0][1])
        self.write(regular + [original, {**mirror, 'price_eur': 15000}])
        self.assertEqual(self.report()['status'], 'insufficient_comparables')

    def test_authorization_schema_and_missing_data(self):
        with patch.dict(os.environ, {'CARBOT_MARKET_CATALOGUE': ''}):
            self.assertEqual(eu_market.compare(QUERY, today=TODAY)['status'], 'disabled')
        self.assertEqual(self.report({**QUERY, 'fuel': None})['status'], 'insufficient_vehicle_data')
        self.write([], license='unknown')
        self.assertEqual(self.report()['status'], 'unavailable')
        self.write([], source='http://invalid.test/fake')
        self.assertEqual(self.report()['status'], 'unavailable')
        self.write([], schema_version=True)
        self.assertEqual(self.report()['status'], 'unavailable')
        self.write([], published_on='2026-04-01')
        self.assertEqual(self.report()['status'], 'stale')

    def test_only_regular_bounded_files_are_opened(self):
        self.path.mkdir()
        self.assertEqual(self.report()['status'], 'unavailable')
        self.path.rmdir()
        with self.path.open('wb') as output:
            output.truncate(eu_market.MAX_BYTES + 1)
        self.assertEqual(self.report()['status'], 'unavailable')

    def test_cache_reuses_index_and_detects_new_revision(self):
        self.write([self.listing(i) for i in range(5)])
        with patch('eu_market._listings', wraps=eu_market._listings) as build:
            self.assertEqual(self.report()['status'], 'ok')
            self.assertEqual(self.report()['status'], 'ok')
            self.assertEqual(build.call_count, 1)
            self.write([self.listing(i) for i in range(4)])
            self.assertEqual(self.report()['status'], 'insufficient_comparables')
            self.assertEqual(build.call_count, 2)
