import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import import_technical_catalogue
import technical_catalogues
from vehicle_evidence import VehicleEvidence


class TechnicalBoundaryTests(TestCase):
    def test_protected_and_conflicting_public_data_are_excluded(self):
        item = VehicleEvidence.technical('local', {'make': 'Renault', 'model': 'Clio'},
            {'status': 'ok', 'technical_evidence': {'make': ['Ford'], 'power_kw': [66]}}, {})
        item.add({'vin': 'restricted'}, source='MyCarPlate', confirmation='indicativa',
                 kind='provider', protected=True)
        self.assertNotIn('power_kw', item.exportable())
        self.assertNotIn('vin', item.exportable())
        self.assertFalse(item.fields['vin'].external_use)

    def test_csv_import_reaches_the_existing_reader_and_preserves_a_valid_revision(self):
        with TemporaryDirectory() as directory:
            src, dst = (Path(directory) / name for name in ('input.csv', 'out.json'))
            headers = dict(make='marca', model='modelo', approval='homologação',
                           variant_version='tvv', cycle='ciclo', fuel_consumption='consumo')
            line = 'Renault;Clio;e2*456;A12;NEDC;4,2\n'
            src.write_text(';'.join(headers.values()) + '\n' + line * 2, encoding='cp1252')
            args = dict(source='ADEME', licence='Licence Ouverte 2.0', published='2024-01-01',
                        columns=headers, encoding='cp1252', delimiter=';')
            self.assertEqual(import_technical_catalogue.convert(src, dst, **args), 1)
            previous = dst.read_bytes()
            with patch.dict(os.environ, {'CARBOT_ADEME_CATALOGUE': str(dst)}):
                records = list(technical_catalogues.matches(
                    dict(make='Renault', model='Clio', approval='e2*456', variant_version='A12'),
                    date(2026, 12, 1)))
            self.assertEqual(records[0][2]['fuel_consumption'], '4.2')
            src.write_text('broken')
            with self.assertRaises(ValueError):
                import_technical_catalogue.convert(src, dst, **args)
            self.assertEqual(dst.read_bytes(), previous)
