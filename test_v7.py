import io
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pypdf import PdfReader

import bot
import clean_dashboard
import evidence_report
import document_specs
import investigation
import pdf_report
import research_plan
import validar_20
import vin_international

VIN = '1HGCM82633A004352'
OTHER = '1HGCM82633A004353'


class Research(unittest.TestCase):
    def test_regional_search_stops_at_quota(self):
        result = {'results': [{'url': 'https://www.mobile.de/fahrzeuge/example',
                               'content': 'Page sans enregistrement'}]}
        with patch.dict(os.environ, {'CARBOT_VIN_EXTRA_SEARCHES': '3', 'CARBOT_RESEARCH_OLLAMA': '0'}), \
                patch.object(vin_international.vp, 'enabled', return_value=True), \
                patch.object(vin_international, '_search', side_effect=[('ok', result), ('quota', None)]) as search:
            report = vin_international.lookup(VIN)
        self.assertEqual(search.call_count, 2)
        self.assertEqual(search.call_args.args[1], 'Germany')
        self.assertEqual(report['attempts'][-1]['status'], 'quota')

    def test_ollama_never_adds_untrusted_values(self):
        with patch.dict(os.environ, {'CARBOT_RESEARCH_OLLAMA': '1'}), \
                patch.object(research_plan, 'ask_local', return_value='["https://example.invalid"]') as ollama:
            self.assertEqual(research_plan.plan(['NL'])[0], 'NL')
        self.assertNotIn(VIN, str(ollama.call_args))

    def test_added_european_source_still_requires_matching_vin(self):
        payload = {'results': [{'url': 'https://www.leboncoin.fr/ad/voitures/123456',
                                'content': f'Numéro VIN: {VIN}; Prix: 12 000 EUR'}]}
        self.assertEqual(vin_international.extract(payload, VIN)[0]['price_eur'], 12000)
        self.assertEqual(vin_international.extract(payload, OTHER), [])

    def test_german_chassis_label_is_not_a_second_vin(self):
        url = 'https://www.mobile.de/auto/123456'
        content = f'Fahrgestellnummer: {VIN}; Kilometerstand: 125.000 km; Preis: 12.500 EUR'
        record, = vin_international.extract({'results': [{'url': url, 'content': content}]}, VIN)
        self.assertEqual((record['km'], record['price_eur']), (125000, 12500))
        self.assertEqual(vin_international.extract(
            {'results': [{'url': url, 'content': f'{content}; {OTHER}'}]}, VIN), [])

    def test_french_publication_date_and_finance(self):
        url = 'https://www.leboncoin.fr/ad/voitures/123456'
        content = f'Numéro VIN: {VIN}; date de publication: 2025-06-08; Kilométrage: 68 000 km; Prix: 399 EUR par mois'
        record, = vin_international.extract({'results': [{'url': url, 'content': content}]}, VIN)
        self.assertEqual(record['date'], '2025-06-08')
        self.assertEqual(record['km'], 68000)
        self.assertNotIn('price_eur', record)

    def test_multilingual_explicit_record(self):
        payload = {'results': [{'url': 'https://www.autoscout24.fr/offres/example?tracking=123',
                                'content': f'Numéro de châssis: {VIN}; Kilométrage: 68 000 km; Prix: 12 000 EUR'}]}
        record, = vin_international.extract(payload, VIN)
        self.assertEqual((record['km'], record['price_eur']), (68000, 12000))
        self.assertNotIn('tracking', record['url'])
        self.assertEqual(vin_international.extract(payload, OTHER), [])


class Evidence(unittest.TestCase):
    def test_document_specs_ignore_ambiguous_values_and_wrong_identity(self):
        text = f'E: {VIN}\nP.1: 1598 cm³\nP.2: 85 kW\nP.2: 75 kW\nCO₂ WLTP: 130 g/km'
        self.assertEqual(document_specs.extract(text, 'VIN', VIN), {
            'displacement': '1598 cm³', 'co2_wltp': '130 g/km',
        })
        self.assertEqual(document_specs.extract(text, 'VIN', OTHER), {})

    def test_import_fields_need_explicit_labels_and_matching_identity(self):
        text = (f'E: {VIN}\nB: 2019-03-30\nPaís de fabrico: França\n'
                'Data da matrícula portuguesa: 2023-02-15\nLetztes Zulassungsland: Deutschland')
        self.assertEqual(document_specs.extract(text, 'VIN', VIN), {
            'first_registration': '2019-03-30', 'portuguese_registration': '2023-02-15',
            'previous_country': 'Alemanha',
        })
        self.assertEqual(document_specs.extract(text, 'VIN', OTHER), {})
        self.assertEqual(document_specs.extract(f'E: {VIN}\nPaís de fabrico: França', 'VIN', VIN), {})

    def test_import_dates_warn_on_disagreement_and_survive_independent_export(self):
        events = [{'event_type': 'Ficha documental: ' + field, 'details': value} for field, value in (
            ('first_registration', '2023-03-30'), ('portuguese_registration', '2019-02-15'),
            ('previous_country', 'Alemanha'),
        )]
        rows = document_specs.display(events)
        bundles = clean_dashboard.independent_pdf_blocks({}, {'document_specs': rows}, {})
        output = pdf_report.blocks_text(bundles)
        self.assertIn('Proveniência e matrícula', output)
        self.assertIn('País de proveniência · Alemanha', output)
        self.assertIn('Datas incompatíveis', output)
        self.assertNotIn('2019-02-15', output)

    def test_battery_specs_keep_units_and_are_separate_from_health(self):
        text = (f'E: {VIN}\nCapacidade bruta da bateria: 77 kWh\nUsable battery capacity: 71.5 kWh\n'
                'Potência máxima de carregamento AC: 11 kW\nMaximum DC charging power: 150 kW\n'
                'Autonomia WLTP: 410 km\nConsumo elétrico homologado: 18,4 kWh/100 km')
        data = document_specs.extract(text, 'VIN', VIN)
        self.assertEqual((data['battery_gross'], data['battery_usable'], data['charge_ac'], data['charge_dc']),
                         ('77 kWh', '71.5 kWh', '11 kW', '150 kW'))
        self.assertEqual(document_specs.extract(text, 'VIN', OTHER), {})
        self.assertNotIn('charge_ac', document_specs.extract(text.replace('11 kW', '11 kWh'), 'VIN', VIN))
        history = {'document_specs': document_specs.display(
            [{'event_type': 'Ficha documental: ' + key, 'details': value} for key, value in data.items()],
        )}
        text = pdf_report.blocks_text(clean_dashboard.independent_pdf_blocks({}, history, {}))
        self.assertIn('Bateria e carregamento', text)
        self.assertIn('Autonomia WLTP · 410 km', text)
        self.assertIn('Carregamento DC · 150 kW', text)
        self.assertNotIn('SoH documental', text)

    def test_incompatible_usable_and_gross_battery_capacities(self):
        rows = document_specs.display([
            {'event_type': 'Ficha documental: battery_gross', 'details': '50 kWh'},
            {'event_type': 'Ficha documental: battery_usable', 'details': '60 kWh'},
        ])
        self.assertEqual(len(rows), 2)
        self.assertTrue(all('incompatíveis' in value for _, value in rows))

    def test_automatic_electric_budget_in_independent_pdf(self):
        import portugal_costs

        data = [('Consumo elétrico homologado', '18.4 kWh/100 km')]
        with patch.dict(os.environ, {'CARBOT_ELECTRIC_TARIFF_EUR_KWH': '0,25'}):
            blocks = clean_dashboard.independent_pdf_blocks({}, {'document_specs': data}, {})
        pdf = pdf_report.blocks_text(blocks)
        self.assertIn('Energia anual estimada · 2 760,0 kWh', pdf)
        self.assertIn('Custo anual estimado · 690,00 €', pdf)
        with patch.dict(os.environ, {'CARBOT_ELECTRIC_TARIFF_EUR_KWH': ''}):
            self.assertIn('tarifa não configurada', dict(portugal_costs.electric_scenario(data))['Custo de carregamento'])
            self.assertEqual(portugal_costs.electric_scenario(
                [('Consumo elétrico homologado', 'Documentos associados divergem')]), [])

    def test_electric_cost_uses_explicit_tariff(self):
        result = investigation.ownership_cost(['eletrico 10000', '20', '0,25', '0', '200'])
        self.assertIn('Carregamento/ano: 500,00 €', result)
        self.assertIn('Total/ano: 700,00 €', result)

    def test_battery_requires_explicit_measurement_date_and_identity(self):
        text = f'VIN: {VIN}\nTest date: 2025-01-03\nSoH measured: 86,5%'
        result = evidence_report.battery_measurement(text, 'VIN', VIN, {})
        self.assertEqual(result['percent'], 86.5)
        for candidate in (text + '\nSoH measured: 62%', text + f'\nVIN: {OTHER}',
                          text.replace('measured', 'estimated'), text.replace('2025-01-03', '2035-01-03')):
            self.assertIsNone(evidence_report.battery_measurement(candidate, 'VIN', VIN, {}))
        self.assertIsNone(evidence_report.battery_measurement(text, 'PLATE', 'AB-12-CD', {}))

    def test_coverage_separates_absence_from_risk(self):
        review = evidence_report.assessment({}, {'mot': {'status': 'unavailable'}}, {})
        self.assertEqual(review['risks'], [])
        self.assertIn('fonte indisponível', dict(review['sources'])['DVSA MOT'])
        self.assertIn('inspeção independente', review['recommendation'])

    def test_chronology_counts_unique_records_and_limits_rendering(self):
        listing = {'date': '2024-05-18', 'source': 'Standvirtual', 'km': 100000, 'price': 10500}
        review = evidence_report.assessment({}, {}, {'listings': [listing] * 10000})
        self.assertEqual(len(review['timeline']), 1)
        self.assertIn('valor anunciado', review['timeline'][0][1])

    def test_cross_source_odometer_disagreement_is_exposed(self):
        analysis = {'timeline': [{'date': '2024-05-18', 'source': 'Documento', 'mileage': 100000}]}
        history = {'mot': {'status': 'ok', 'tests': [{'date': '2024-05-18', 'result': 'PASSED', 'km': 80000}]}}
        review = evidence_report.assessment(analysis, history, {})
        self.assertTrue(any('diferentes entre fontes' in risk for risk in review['risks']))

    def test_pdf_exports_user_visible_evidence(self):
        pdf = pdf_report.render_pdf(VIN, 'Cronologia consolidada\nAvaliação de compra')
        text = ''.join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
        self.assertIn('Avaliação de compra', text)


class ForeignHistory(unittest.TestCase):
    def test_histovec_pdf_imports_table_with_its_source(self):
        from analyzer import parse_pdf_detailed
        from pathlib import Path
        from reportlab.pdfgen import canvas
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            path = Path(folder) / 'exemplo.pdf'
            pdf = canvas.Canvas(str(path))
            for index, line in enumerate([
                'HistoVec - Rapport', f'Numéro VIN: {VIN}', 'Date | Kilométrage',
                '08/06/2025 | 123 456 km', '08/06/2025 | 123 456 km',
                'Historique administratif', '09/06/2025 | 5 km',
            ]):
                pdf.drawString(40, 770 - index * 18, line)
            pdf.save()
            event, = parse_pdf_detailed(str(path), enable_ocr=False)['events']
        self.assertEqual((event['date'], event['mileage'], event['source'], event['vin']),
                         ('2025-06-08', 123456, 'HistoVec', VIN))
        self.assertFalse(event['verified'])

    def test_car_pass_rejects_missing_or_conflicting_vin_and_fuzzy_rows(self):
        from foreign_history import readings

        table = 'Car-Pass\nDatum | Kilometerstand\n08/06/2025 123.456 km'
        self.assertEqual(readings([table], 'digest', ['ocr']), [])
        self.assertEqual(readings([table + f'\nChassisnummer: {VIN}\nVIN: {OTHER}'], 'digest', ['ocr']), [])
        text = table + f'\nChassisnummer: {VIN}\n08/06/2025 12 km na onderhoud'
        event, = readings([text], 'digest', ['ocr'])
        self.assertEqual((event['source'], event['method'], event['mileage']), ('Car-Pass', 'ocr', 123456))

class GermanInspection(unittest.TestCase):
    def test_both_inspectors_extract_explicit_inspection_reading(self):
        from foreign_history import readings
        for source in ('TÜV', 'DEKRA'):
            with self.subTest(source=source):
                text = (f'{source} Bericht\nUntersuchungsbericht\nFahrgestellnummer: {VIN}\n'
                        'Prüfdatum: 08.06.2025\nKilometerstand: 123.456 km\nNächste HU: 08.06.2027')
                event, = readings([text], 'digest', ['ocr'])
                self.assertEqual((event['date'], event['mileage'], event['source']), ('2025-06-08', 123456, source))
                self.assertFalse(event['verified'])

    def test_explicit_outcome_survives_to_pdf_and_ambiguous_is_omitted(self):
        from foreign_history import inspection_rows, readings
        base = (f'DEKRA\nUntersuchungsbericht\nFahrgestellnummer: {VIN}\n'
                'Prüfdatum: 08.06.2025\nKilometerstand: 123.456 km')
        failed = base + '\nPrüfergebnis: nicht bestanden'
        event, = readings([failed], 'digest', ['ocr'])
        rows = inspection_rows([event])
        self.assertEqual(rows, [('2025-06-08', 'DEKRA · Reprovada')])
        pdf_text = pdf_report.blocks_text(clean_dashboard.independent_pdf_blocks(
            {}, {'document_inspections': rows}, {},
        ))
        self.assertIn('DEKRA · Reprovada', pdf_text)
        approved = base + '\nPrüfergebnis: bestanden'
        self.assertEqual(inspection_rows(readings([failed, approved], 'digest', ['ocr', 'ocr'])), [])
        self.assertEqual(inspection_rows(readings([base], 'digest', ['ocr'])), [])

    def test_explicit_defect_counts_reach_pdf_including_zero(self):
        from foreign_history import readings, inspection_rows
        text = (f'DEKRA\nUntersuchungsbericht\nFahrgestellnummer: {VIN}\n'
                'Prüfdatum: 08.06.2025\nKilometerstand: 123.456 km\n'
                'Anzahl geringer Mängel: 0\nAnzahl erheblicher Mängel: 2\ngefährliche Mängel')
        event, = readings([text], 'digest', ['ocr'])
        self.assertEqual(event['inspection_defects'], {'minor': 0, 'major': 2})
        import database
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder, patch.object(database, 'DB_NAME', str(Path(folder) / 'test.db')):
            database.init_db()
            database.upsert_vehicle(VIN, {})
            self.assertEqual(bot._store_candidates(VIN, [event], 'VIN', VIN, 'relatorio.pdf'), (1, 0))
            _, stored = database.get_vehicle_data(VIN)
            persisted = bot._read_events(stored)
        export = pdf_report.blocks_text(clean_dashboard.independent_pdf_blocks(
            {}, {'document_inspections': inspection_rows(persisted)}, {},
        ))
        self.assertIn('Deficiências ligeiras: 0', export)
        self.assertIn('Deficiências graves: 2', export)
        self.assertNotIn('Deficiências perigosas', export)

    def test_mismatched_pdfs_do_not_pair_data_across_pages(self):
        from foreign_history import readings
        page = f'DEKRA\nHauptuntersuchung\nFahrgestellnummer: {VIN}'
        self.assertEqual(readings([page + '\nPrüfdatum: 08.06.2025',
                                   page + '\nKilometerstand: 123.456 km'], 'digest', ['ocr', 'ocr']), [])
        self.assertEqual(readings([page + f'\nVIN: {OTHER}\nPrüfdatum: 08.06.2025'
                                   '\nKilometerstand: 123.456 km'], 'digest', ['ocr']), [])


class ReportPresentation(unittest.TestCase):
    def test_compact_keeps_real_values_and_hides_redundant_rows(self):
        items = [
            {'title': 'Ficha técnica', 'rows': [('Potência', '86 hp'), ('Potência (kW)', '63 kW'),
                                                ('Versão possível', 'Catálogo')], 'images': []},
            {'title': 'Validação técnica', 'rows': [('Cilindrada', 'Confirmar no DUA')], 'images': []},
            {'title': 'Estado da investigação', 'rows': [('Leilões', 'Sem estado')], 'images': []},
        ]
        compact = clean_dashboard.compact_blocks(items)
        self.assertEqual(compact[0]['rows'], [('Potência', '86 hp')])
        self.assertEqual([block['title'] for block in compact], ['Ficha técnica', 'Validação técnica'])

    def test_disputed_displacement_is_not_presented_as_confirmed(self):
        technical = {'title': 'Ficha técnica', 'rows': [('Cilindrada', '1600 cm³')], 'images': []}
        warning = {'title': 'Validação técnica',
                   'rows': [('Cilindrada', '1600 cm³ incompatível com 1200 cm³ nominais')],
                   'images': []}
        self.assertEqual(clean_dashboard.compact_blocks([technical])[0]['rows'], technical['rows'])
        compact = clean_dashboard.compact_blocks([technical, warning])
        self.assertEqual(compact[0]['rows'], [('Cilindrada', 'Por confirmar no DUA')])
        self.assertEqual(compact[1]['rows'], warning['rows'])

    def test_associated_document_supplies_displacement_without_erasing_disagreement(self):
        ficha = {'title': 'Ficha técnica', 'rows': [('Cilindrada', '1600 cm³')], 'images': []}
        warning = {'title': 'Validação técnica', 'rows': [('Cilindrada', 'Divergência')], 'images': []}
        document = {'title': 'Ficha técnica documental', 'rows': [('Cilindrada', '1197 cm³')], 'images': []}
        blocks = clean_dashboard.compact_blocks([ficha, warning, document])
        self.assertEqual(blocks[0]['rows'], [('Cilindrada', '1197 cm³ · Documento associado')])
        self.assertEqual(blocks[1]['rows'], warning['rows'])
        document['rows'] = [('Cilindrada', 'Documentos associados divergem')]
        self.assertEqual(clean_dashboard.compact_blocks([ficha, document])[0]['rows'],
                         [('Cilindrada', 'Por confirmar no DUA')])

    def test_independent_pdf_has_vector_price_chart_for_exact_vin_history(self):
        history = {'vin_web': {'status': 'ok', 'records': [
            {'category': 'Anúncio', 'date': '2025-01-03', 'price_eur': 10000},
            {'category': 'Anúncio', 'date': '2025-01-10', 'price_eur': 9500},
            {'category': 'Leilão', 'date': '2025-01-11', 'price_eur': 5000},
        ]}}
        blocks = clean_dashboard.independent_pdf_blocks({}, history, {})
        series = pdf_report.chart_series(blocks, 'price')
        self.assertEqual([price for _, price in series[0][1]], [10000, 9500])
        pdf = pdf_report.render_pdf(VIN, pdf_report.blocks_text(blocks), prices=series)
        text = ''.join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
        self.assertIn('Preços anunciados · pesquisa por VIN', text)
        self.assertIn('03/01/2025', text)
        history['vin_web']['records'].append({'category': 'Anúncio', 'date': '2025-01-10', 'price_eur': 14000})
        self.assertEqual(pdf_report.chart_series(clean_dashboard.independent_pdf_blocks({}, history, {}), 'price'), [])

    def test_pdf_mileage_chart_keeps_dated_zero_and_suppresses_conflicts(self):
        timeline = [{'date': '2025-01-03', 'mileage': 0, 'source': 'Documento'},
                    {'date': '2025-02-04', 'mileage': 1600, 'source': 'Documento'}]
        blocks = clean_dashboard.independent_pdf_blocks({'timeline': timeline}, {}, {})
        series = pdf_report.chart_series(blocks, 'km')
        self.assertEqual([value for _, value in series[0][1]], [0, 1600])
        pdf = pdf_report.render_pdf(VIN, pdf_report.blocks_text(blocks), mileage=series)
        text = ''.join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
        self.assertIn('Evolução da quilometragem', text)
        self.assertIn('04/02/2025', text)
        timeline.append({'date': '2025-02-04', 'mileage': 1000, 'source': 'Outra fonte'})
        blocks = clean_dashboard.independent_pdf_blocks({'timeline': timeline}, {}, {})
        self.assertEqual(pdf_report.chart_series(blocks, 'km'), [])
        self.assertIn('1 000 km', pdf_report.blocks_text(blocks))

    def test_pdf_keeps_independent_documents_and_omits_recall_matches(self):
        history = {'document_specs': [('Cilindrada', '1197 cm³')],
                   'battery_rows': [('2025-01-03', '86%')],
                   'recalls': {'status': 'ok', 'records': [{'reason': 'PROTECTED MATCH'}], 'total': 1}}
        photos = {'status': 'ok', 'listings': [{'source': 'OLX', 'price': 9000, 'date': '2025-01-03'}]}
        blocks = clean_dashboard.independent_pdf_blocks({}, history, photos)
        pdf = pdf_report.render_pdf(VIN, pdf_report.blocks_text(blocks))
        text = ''.join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
        for value in ('1197', '86%', '9 000', 'RappelConso'):
            self.assertIn(value, text)
        self.assertNotIn('PROTECTED MATCH', text)


class ImportBudget(unittest.TestCase):
    def test_budget_uses_explicit_quotes_and_is_in_independent_pdf(self):
        document = (f'E: {VIN}\nPaís de proveniência: Alemanha\nTransporte orçamentado: 800,50 €\n'
                    'Legalização estimada: 300 EUR\nIVA adicional e direitos estimados: 0 EUR')
        data = document_specs.extract(document, 'VIN', VIN)
        rows = document_specs.display([{'event_type': 'Ficha documental: ' + key, 'details': value}
                                       for key, value in data.items()])
        budget = document_specs.import_budget(rows, 12000)
        blocks = clean_dashboard.independent_pdf_blocks({}, {'document_specs': rows, 'import_budget': budget}, {})
        export = pdf_report.blocks_text(blocks)
        self.assertIn('Orçamento de importação', export)
        self.assertIn('ISV estimado no documento · Por apurar', export)
        self.assertIn('Subtotal conhecido · 13 100,50 €', export)
        self.assertNotIn('Total estimado ·', export)

    def test_recent_independent_foreign_listing_supplies_price_without_commands(self):
        from datetime import date
        stamp = date.today().isoformat()
        listing = {'category': 'Anúncio', 'date': stamp, 'price_eur': 11000,
                   'url': 'https://www.mobile.de/auto/123'}
        provenance = [('País de proveniência', 'Alemanha')]
        rows = dict(document_specs.import_budget(provenance, listings=[listing]))
        self.assertEqual(rows[f'Preço anunciado · {stamp}'], '11 000,00 €')
        conflict = dict(document_specs.import_budget(provenance, listings=[listing, dict(listing, price_eur=15000)]))
        self.assertEqual(conflict['Preço pedido · anúncios divergentes'], 'Por apurar')

    def test_vehicle_with_portuguese_registration_does_not_get_import_quote(self):
        self.assertEqual(document_specs.import_budget([('País de proveniência', 'Alemanha'),
                                                        ('Matrícula portuguesa desde', '2025-05-01')], 12000), [])
        self.assertEqual(document_specs.import_budget([], 12000), [])

class Export(unittest.IsolatedAsyncioTestCase):
    async def test_pdf_rejects_snapshot_for_another_vehicle(self):
        update = SimpleNamespace(effective_user=SimpleNamespace(id=1),
                                 message=SimpleNamespace(reply_text=AsyncMock(), reply_document=AsyncMock()))
        context = SimpleNamespace(user_data={'pdf_snapshot': {'selected': ('VIN', OTHER, 'other')}})
        with patch.object(bot, '_allowed', return_value=True), \
                patch.object(bot, '_active', return_value=('VIN', VIN, 'current')), \
                patch.object(pdf_report, 'render_pdf') as render:
            await bot.pdf_cmd(update, context)
        render.assert_not_called()
        update.message.reply_document.assert_not_awaited()


class Validation(unittest.TestCase):
    def test_displacement_validation_counts_unconfirmed_as_missing(self):
        example = {'id': 'caso-01', 'grupo': 'PT antigo', 'testado': 'sim',
                   'cilindrada_referencia': '1197', 'cilindrada_bot': 'Por confirmar no DUA'}
        self.assertEqual(validar_20.evaluate([example])[2]['cilindrada']['encontrado'], 0)
        example['cilindrada_bot'] = '1197 cm³ · Documento associado'
        self.assertEqual(validar_20.evaluate([example])[2]['cilindrada']['correto'], 1)

    def test_paired_metrics_and_consent(self):
        rows = [{'id': str(i), 'grupo': validar_20.GROUPS[i % 4], 'testado': 'sim',
                 'autorizado': 'sim', 'eletrico': 'sim' if i == 1 else 'não',
                 'vin_referencia': VIN, 'vin_bot': VIN, 'tempo_segundos': '1,5',
                 'erros_dvsa': '0'} for i in range(20)]
        count, versions = validar_20.paired(rows, rows)
        self.assertEqual(count, 20)
        self.assertEqual(versions[1][1]['tempo_segundos'], (20, 1.5))
        self.assertEqual(versions[1][1]['erros_dvsa'], (20, 0))
        rows[0]['autorizado'] = 'não'
        with self.assertRaises(ValueError):
            validar_20.paired(rows, rows)
