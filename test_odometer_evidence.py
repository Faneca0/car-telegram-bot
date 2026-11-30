import unittest
from datetime import date

from odometer_evidence import reconcile


TODAY = date(2026, 11, 29)


def document(stamp, km, source='HistoVec', **values):
    return {
        'date': stamp, 'mileage': km, 'source': source, 'method': 'pdf_text',
        'identity_matched': True, **values,
    }


class OdometerEvidenceTests(unittest.TestCase):
    def test_same_day_ad_and_later_published_decline_are_separate(self):
        analysis = {'odometer_evidence': [document('2024-03-01', 120000)]}
        photos = {'status': 'ok', 'listings': [
            {'date': '2024-03-01', 'km': 119999, 'source': 'Standvirtual'},
            {'date': '2024-04-01', 'km': 100000, 'source': 'OLX'},
            {'date': '2024-04-02', 'km': 119900, 'source': 'OLX'},
        ]}
        rows = dict(reconcile(analysis, {}, photos, today=TODAY))
        self.assertEqual(set(rows), {'Anúncio difere no mesmo dia', 'Anúncio posterior indica menos km'})
        self.assertIn('01/03/2024 · 120 000 km · HistoVec', rows['Anúncio difere no mesmo dia'])
        self.assertIn('01/04/2024 · 100 000 km · OLX', rows['Anúncio posterior indica menos km'])

    def test_mirrored_ads_merge_and_never_supply_documentary_corroboration(self):
        analysis = {'timeline': [document('2024-03-01', 120000)]}
        photos = {'status': 'ok', 'listings': [
            {'date': '2024-04-01', 'km': 100000, 'source': 'OLX'},
            {'date': '2024-04-01', 'km': 100000, 'source': 'Standvirtual'},
        ]}
        history = {'vin_web': {'status': 'ok', 'records': [
            {'date': '2024-04-01', 'km': 100000, 'category': 'Anúncio',
             'url': 'https://www.olx.pt/d/anuncio/example'},
            {'date': '2024-04-01', 'km': 100000, 'category': 'Anúncio',
             'url': 'https://www.mobile.de/cars/example'},
        ]}}
        rows = reconcile(analysis, history, photos, today=TODAY)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0][1].endswith('OLX, Standvirtual, mobile.de'))
        self.assertEqual(reconcile({}, history, photos, today=TODAY), [])

    def test_named_documentary_sources_corroborate_except_for_copies(self):
        first = document('2024-04-01', 100000, 'HistoVec', source_hash='first')
        second = document('2024-04-01', 100000, 'DEKRA', source_hash='other')
        self.assertEqual(
            reconcile({'odometer_evidence': [first, first, second]}, {}, {}, today=TODAY),
            [('Coincidência documental', '01/04/2024 · 100 000 km · DEKRA, HistoVec')],
        )
        second['source_hash'] = first['source_hash']
        self.assertEqual(reconcile({'odometer_evidence': [first, second]}, {}, {}, today=TODAY), [])

    def test_disputed_documentary_date_is_not_baseline_for_ads(self):
        analysis = {'alerts': [{'code': 'SAME_DAY_CONFLICT', 'evidence': [
            document('2024-04-01', 100000, 'DEKRA'),
            document('2024-04-01', 120000, 'HistoVec'),
        ]}]}
        photos = {'status': 'ok', 'listings': [
            {'date': '2024-04-03', 'km': 80000, 'source': 'OLX'},
        ]}
        rows = reconcile(analysis, {}, photos, today=TODAY)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], 'Divergência documental')
        self.assertIn('100 000 km · DEKRA', rows[0][1])
        self.assertIn('120 000 km · HistoVec', rows[0][1])

    def test_latest_conflicts_keep_both_values_even_from_the_same_source(self):
        analysis = {'odometer_evidence': [document('2024-01-01', 80000),
                                          document('2024-03-01', 90000),
                                          document('2024-03-01', 100000)]}
        photos = {'status': 'ok', 'listings': [
            {'date': '2024-04-03', 'km': 110000, 'source': 'OLX'},
            {'date': '2024-04-03', 'km': 120000, 'source': 'Standvirtual'},
            {'date': '2024-04-02', 'km': 130000, 'source': 'OLX'},
        ]}
        rows = dict(reconcile(analysis, {}, photos, today=TODAY, include_latest=True))
        self.assertEqual(set(rows), {'Última data documental com divergência',
                                     'Última data de anúncios com divergência'})
        self.assertEqual(rows['Última data documental com divergência'],
                         '01/03/2024 · 90 000 km · HistoVec / 01/03/2024 · 100 000 km · HistoVec')
        self.assertEqual(rows['Última data de anúncios com divergência'],
                         '03/04/2024 · 110 000 km · OLX / 03/04/2024 · 120 000 km · Standvirtual')

    def test_excludes_wrong_identity_unverified_lookup_and_ineligible_records(self):
        analysis = {'odometer_evidence': [
            document('2024-01-01', 130000, identity_matched=False),
            document('2024-02-01', 130000, 'DVSA MOT', method='API DVSA', verified=False),
            document('2024-04-01', 150000, 'Utilizador', method='manual'),
            document('2027-01-01', 150000),
        ]}
        photos = {'status': 'ok', 'listings': [
            {'date': '2024-04-03', 'km': 80000, 'source': 'OLX'},
        ]}
        history = {'mot': {'status': 'ok', 'vin_echo': False, 'tests': [
            {'date': '2024-02-01', 'km': 500000},
        ]}}
        self.assertEqual(reconcile(analysis, history, photos, today=TODAY), [])
        history['mot']['vin_echo'] = True
        self.assertEqual(len(reconcile(analysis, history, photos, today=TODAY)), 1)
        history['identity_conflict'] = True
        self.assertEqual(reconcile(analysis, history, photos, today=TODAY), [])

    def test_cross_source_aliases_do_not_duplicate_dvsa(self):
        analysis = {'timeline': [
            document('2024-01-01', 130000, 'DVSA MOT', method='API DVSA', verified=True),
        ]}
        history = {'mot': {'status': 'ok', 'vin_echo': True, 'tests': [
            {'date': '2024-01-01', 'km': 130000},
        ]}}
        self.assertEqual(reconcile(analysis, history, {}, today=TODAY), [])
