import io
import json
import time
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from pypdf import PdfReader

import bot
import clean_dashboard
import database
import document_specs
import finance_report
import investigation_pt
import mechanical_catalogue
import mechanical_report
import pdf_report


TODAY = date(2026, 11, 30)
VIN = '1HGCM82633A004352'
# Real configurations listed in the OEM sources and the licensed ADEME extract.
REFERENCE_CASES = (
    ('Toyota Tech KSP211', dict(make='Toyota', model='Yaris', fuel='Gasolina', variant_version='KSP211',
                                displacement='998 cm³', first_registration='2021-06-10'), '1KR'),
    ('Toyota Tech MXPA11', dict(make='Toyota', model='Yaris', fuel='Gasolina', variant_version='MXPA11',
                                displacement='1490 cm³', first_registration='2021-06-10'), 'Dynamic Force M15A'),
    ('Toyota Tech MXPH13', dict(make='Toyota', model='Yaris', fuel='Híbrido', variant_version='MXPH13',
                                displacement='1490 cm³', first_registration='2024-06-10'), 'Dynamic Force M15A HEV'),
    ('Mazda Europe CX-5 diesel', dict(make='Mazda', model='CX-5', fuel='Diesel', generation='KF',
                                       displacement='2191 cm³'), 'SKYACTIV-D 2.2'),
    ('Mazda Europe CX-5 gasolina', dict(make='Mazda', model='CX-5', fuel='Gasolina', generation='KF',
                                         displacement='1998 cm³'), 'SKYACTIV-G 2.0'),
    ('Hyundai Kona SX2', dict(make='Hyundai', model='Kona', fuel='Gasolina', generation='SX2',
                              displacement='998 cm³'), 'Smartstream G1.0 T-GDi'),
    ('Volkswagen Golf VIII 1.5', dict(make='Volkswagen', model='Golf', fuel='Gasolina', generation='VIII',
                                    displacement='1498 cm³', power='110 kW'), 'EA 211 TSI evo'),
    ('Tesla Portugal Model 3', dict(make='Tesla', model='Model 3', fuel='Elétrico'), 'Tesla BEV'),
    ('Tesla Portugal Model Y', dict(make='Tesla', model='Model Y', fuel='Elétrico'), 'Tesla BEV'),
    ('Toyota Yaris sem versão', dict(make='Toyota', model='Yaris', fuel='Gasolina'), None),
    ('Toyota código incompatível', dict(make='Toyota', model='Yaris', fuel='Gasolina',
                                        engine_code='M15A-FXE', displacement='998 cm³'), None),
    ('SEAT Leon 1.5 tabela oficial', dict(make='SEAT', model='Leon', fuel='Gasolina', displacement='1498 cm³'), None),
)


def docs(**fields):
    return [(document_specs.FIELDS[key][0], value) for key, value in fields.items()]


def sections(data):
    return {title: rows for title, rows, _ in data['sections']}


class MechanicalCatalogueTests(TestCase):
    def test_known_ambiguous_incompatible_configurations(self):
        correct = 0
        for tag, fields, expected in REFERENCE_CASES:
            with self.subTest(tag):
                report = sections(mechanical_report.build(docs(**fields), {}, [], today=TODAY))
                identity = dict(report['Identificação mecânica'])
                self.assertEqual(identity.get('Família identificada'), expected)
                if tag == 'Toyota Yaris sem versão':
                    self.assertIn('1KR', identity['Famílias possíveis'])
                    self.assertNotIn('Manutenção preventiva', report)
                if 'incompatível' in tag:
                    self.assertIn('Correspondência suspensa', identity)
                    self.assertNotIn('Manutenção preventiva', report)
                if tag.startswith('SEAT'):
                    rows = report['Identificação mecânica']
                    self.assertTrue(any('96 kW' in text for _, text in rows))
                    self.assertTrue(any('110 kW' in text for _, text in rows))
                correct += 1
        self.assertEqual(correct, len(REFERENCE_CASES))

    def test_document_disagreement_suspends_candidate(self):
        result = mechanical_report.build(
            docs(make='Peugeot', model='208', displacement='Documentos associados divergem', fuel='Gasolina'),
            {}, [], today=TODAY,
        )
        report = sections(result)
        self.assertIn('Correspondência suspensa', dict(report['Identificação mecânica']))
        self.assertFalse(any('PureTech' in value for items in report.values() for _, value in items))

    def test_conflict_inside_one_document(self):
        text = f'VIN: {VIN}\nP.1: 998 cm³\nP.1: 1490 cm³'
        fields = document_specs.extract(text, 'VIN', VIN, include_conflicts=True)
        self.assertEqual(fields['displacement'], document_specs.CONFLICT)
        events = [dict(event_type='Ficha documental: displacement', details=fields['displacement'])]
        self.assertEqual(document_specs.display(events), [('Cilindrada', document_specs.CONFLICT)])

    def test_index_reproducible_and_priority_brands(self):
        with TemporaryDirectory() as directory:
            index = Path(directory) / 'catalogue.sqlite3'
            mechanical_catalogue.build(index)
            self.assertEqual(mechanical_catalogue.coverage(index), mechanical_catalogue.coverage())
        expected = {'bmw', 'mercedes', 'volkswagen', 'audi', 'seat', 'skoda', 'peugeot', 'citroen', 'opel',
                    'renault', 'dacia', 'ford', 'fiat', 'toyota', 'hyundai', 'kia', 'volvo', 'nissan', 'mazda', 'tesla'}
        with mechanical_catalogue.connect() as db:
            self.assertLessEqual(expected, {row[0] for row in db.execute('SELECT DISTINCT make FROM variant')})

    def test_electric_plans_use_the_applicable_manufacturer_edition(self):
        def report(make, model, fuel='Elétrico', local=None, **data):
            rows = docs(make=make, model=model, fuel=fuel, **data)
            return sections(mechanical_report.build(rows, local or {}, [], mileage=65000, today=TODAY))

        ev6 = dict(report('Kia', 'EV6', local={'year': 2026})['Manutenção preventiva'])
        self.assertIn('120 meses / 180 000 km', ev6['líquido de refrigeração'])
        self.assertIn('48 meses / 60 000 km', ev6['óleo do redutor'])
        niro = dict(report('Kia', 'e-Niro', model_year='2022')['Manutenção preventiva'])
        self.assertIn('36 meses / 60 000 km', niro['líquido de refrigeração'])
        self.assertIn('confirmar comprovativo', niro['líquido de refrigeração'])
        self.assertIn('24 meses', dict(report('Škoda', 'Enyaq')['Manutenção preventiva'])['revisão periódica'])
        self.assertNotIn('Manutenção preventiva', report('Kia', 'Niro', 'Híbrido', model_year='2022'))
        self.assertNotIn('Manutenção preventiva', report('Kia', 'EV6', model_year='2025'))
        unknown = report('Kia', 'EV6', first_registration='2026-01-01')
        self.assertNotIn('Manutenção preventiva', unknown)
        self.assertIn('Ano-modelo por confirmar', dict(unknown['Identificação mecânica']))
        conflict = report('Kia', 'EV6', local={'year': 2025}, model_year='2026')
        self.assertIn('Correspondência suspensa', dict(conflict['Identificação mecânica']))
        self.assertNotIn('Manutenção preventiva', conflict)

    def test_mazda3_bp_requires_the_engine_family_for_maintenance(self):
        def report(model='Mazda3', generation='BP', fuel='Híbrido', cc='1998 cm³',
                   power='', gearbox='Manual'):
            rows = docs(make='Mazda', model=model, generation=generation, fuel=fuel,
                        displacement=cc, power=power, gearbox=gearbox)
            return sections(mechanical_report.build(rows, {}, [], mileage=70000, today=TODAY))

        skyactiv_g = dict(report(model='Mazda 3', power='90 kW')['Manutenção preventiva'])
        self.assertIn('120 000 km', skyactiv_g['velas de ignição'])
        self.assertIn('180 000 km', skyactiv_g['óleo da caixa manual'])
        skyactiv_x = dict(report(power='132 kW', gearbox='Automática')['Manutenção preventiva'])
        self.assertIn('64 000 km', skyactiv_x['velas de ignição'])
        self.assertIn('indicador de manutenção', skyactiv_x['óleo e filtro do motor'])
        self.assertNotIn('óleo da caixa manual', skyactiv_x)
        diesel = dict(report(fuel='Diesel', cc='1759 cm³', power='85 kW')['Manutenção preventiva'])
        self.assertIn('120 meses / 200 000 km', diesel['líquido de refrigeração'])
        self.assertNotIn('velas de ignição', diesel)
        ambiguous = report()
        self.assertIn('Famílias possíveis', dict(ambiguous['Identificação mecânica']))
        self.assertNotIn('Manutenção preventiva', ambiguous)
        self.assertNotIn('Manutenção preventiva', report(power='137 kW'))
        self.assertNotIn('Manutenção preventiva', report(generation='BM', power='90 kW'))

    def test_sportage_plans_distinguish_engine_fuel_and_timing_belt_operations(self):
        def report(fuel, *, year='2024', cc='1598 cm³', events=()):
            rows = docs(make='Kia', model='Sportage', fuel=fuel, model_year=year, displacement=cc)
            return sections(mechanical_report.build(rows, {}, events, mileage=125000, today=TODAY))

        petrol = dict(report('Gasolina')['Manutenção preventiva'])
        self.assertIn('12 meses / 15 000 km', petrol['óleo e filtro do motor'])
        self.assertIn('6 meses / 7 500 km', petrol['óleo e filtro do motor'])
        self.assertIn('75 000 km', petrol['velas de ignição'])
        self.assertNotIn('distribuição', petrol)
        inspected = dict(event_type='Manutenção documental', event_date='2026-01-01',
                         details='inspecao_distribuicao|120000')
        diesel = dict(report('Diesel', events=[inspected])['Manutenção preventiva'])
        self.assertIn('24 meses / 20 000 km', diesel['óleo e filtro do motor'])
        self.assertIn('120 000 km', diesel['inspeção da correia de distribuição'])
        self.assertIn('Dentro dos limites', diesel['inspeção da correia de distribuição'])
        self.assertIn('240 000 km', diesel['distribuição'])
        self.assertIn('Confirmar a última intervenção', diesel['distribuição'])
        self.assertNotIn('velas de ignição', diesel)
        self.assertNotIn('Manutenção preventiva', report('Híbrido'))
        self.assertNotIn('Manutenção preventiva', report('Gasolina', year='2025'))
        self.assertNotIn('Manutenção preventiva', report('Gasolina', cc='1999 cm³'))
        unknown = report('Diesel', cc='')
        self.assertNotIn('Manutenção preventiva', unknown)
        self.assertIn('Cilindrada por confirmar', dict(unknown['Identificação mecânica']))

    def test_public_exact_plate_can_supply_explicit_model_year(self):
        def evidence(label):
            return investigation_pt.extract([{'results': [{
                'url': 'https://www.standvirtual.com/carros/anuncio/kia-ev6-ID8P1234.html',
                'content': f'Matrícula: AB-12-CD\nMarca: Kia\nModelo: EV6\n'
                           f'Combustível: Elétrico\n{label}: 2026',
            }]}], 'AB-12-CD')

        self.assertNotIn('model_year', evidence('Ano de matrícula'))
        local = {key: values[0] for key, values in evidence('Ano-modelo').items()}
        self.assertEqual(local['model_year'], 2026)
        local['specs_source'] = 'Anúncio público associado por matrícula'
        report = sections(mechanical_report.build([], local, [], today=TODAY))
        self.assertIn('se a identificação anunciada se confirmar',
                      dict(report['Manutenção preventiva'])['líquido de refrigeração'])
        self.assertEqual(document_specs.extract(f'VIN: {VIN}\nAno-modelo: 2026', 'VIN', VIN),
                         {'model_year': '2026'})

    def test_quotes_and_history_need_identity_and_confirmation(self):
        text = f"""VIN: {VIN}
Manutenção efetuada: oleo_motor | 2025-05-29 | 41500
Orçamento oficina: travoes | 2026-11-20 | 210,50 | 295
Avaria documentada: travoes | 2026-11-20
"""
        self.assertFalse(mechanical_report.evidence_from_document(
            text, document_specs.matches_identity(text, 'VIN', 'WVWZZZ1JZXW000001')))
        facts = mechanical_report.evidence_from_document(text, document_specs.matches_identity(text, 'VIN', VIN))
        self.assertEqual(len(facts), 3)
        events = [dict(event_type=kind, event_date=stamp, details=value) for kind, stamp, value in facts]
        rows = docs(make='Toyota', model='Yaris', fuel='Gasolina', variant_version='KSP211',
                    displacement='998 cm³', first_registration='2021-06-01')
        result = mechanical_report.build(rows, {}, events, mileage=42000, today=TODAY)
        report = sections(result)
        plan = dict(report['Manutenção preventiva'])
        self.assertIn('Intervalo atingido', plan['óleo e filtro do motor'])
        self.assertIn('Avaria indicada em documento associado', dict(report['Verificações antes da compra · mecânica']))
        ownership = finance_report.build(rows, 'VIN', 9000, (), {}, today=TODAY, repair_quotes=result['quotes'])
        project = dict(ownership['propriedade'][1])
        self.assertIn('9 210,50 €–9 295,00 €', project['1 ano'])
        empty = mechanical_report.build(rows, {}, [], mileage=42000, today=TODAY)
        self.assertIn('confirmar comprovativo', dict(sections(empty)['Manutenção preventiva'])['óleo e filtro do motor'])

    def test_recall_market_and_aggregates(self):
        data = mechanical_report.build(docs(make='Ford', model='EcoSport', fuel='Gasolina'), {}, [], today=TODAY)
        self.assertNotIn('23V-905', repr(data))
        us = mechanical_report.build(docs(make='Ford', model='EcoSport', fuel='Gasolina',
                                          first_country='Estados Unidos'), {}, [], today=TODAY)
        self.assertIn('23V-905', repr(us))
        tesla = mechanical_report.build(docs(make='Tesla', model='Model Y', fuel='Elétrico'), {}, [], today=TODAY)
        self.assertIn('17,3%', dict(sections(tesla)['Fiabilidade · dados agregados'])['Inspeções · TÜV'])
        self.assertNotIn('SoH medido', repr(tesla))

    def test_ollama_output_cannot_add_or_remove_facts(self):
        rows = [('a', 'Verificação a'), ('b', 'Verificação b')]
        self.assertEqual(mechanical_report.rank_checks(rows, lambda *_: '[1,0]'), rows[::-1])
        self.assertEqual(mechanical_report.rank_checks(rows, lambda *_: '[0,0]'), rows)
        self.assertEqual(mechanical_report.rank_checks(rows, lambda *_: '{"preço":"10 000 €"}'), rows)

    def test_pdf_includes_independent_clickable_sources(self):
        mechanical = mechanical_report.build(docs(make='Tesla', model='Model Y', fuel='Elétrico'), {}, [], today=TODAY)
        blocks = clean_dashboard.independent_pdf_blocks({}, {'mechanical': mechanical}, {})
        data = pdf_report.render_pdf(VIN, pdf_report.blocks_text(blocks))
        pdf = PdfReader(io.BytesIO(data))
        links = [annotation.get_object().get('/A', {}).get('/URI') for page in pdf.pages
                 for annotation in page.get('/Annots', [])]
        self.assertTrue(any(link and 'tesla.com' in link for link in links))
        self.assertTrue(any('Manutenção preventiva' in page.extract_text() for page in pdf.pages))

    def test_idae_optional_exact_homologation(self):
        fields = dict(make='Toyota', model='Yaris', approval='e6*2018/858*0001*00',
                      variant_version='KSP211', engine_code='1KR-FE', fuel='Gasolina')
        with TemporaryDirectory() as directory:
            file = Path(directory) / 'idae.json'
            file.write_text(json.dumps(dict(schema_version=1, source='IDAE', published_on='2026-11-01',
                                            license='fixture for tests', vehicles=[fields])))
            with patch.dict('os.environ', {'CARBOT_IDAE_CATALOGUE': str(file)}):
                result = mechanical_report.build(docs(**fields), {}, [], today=TODAY)
        self.assertIn('Código corroborado por homologação', dict(sections(result)['Identificação mecânica']))


class TelegramMechanicalFlow(IsolatedAsyncioTestCase):
    async def test_report_uses_documents_when_provider_has_other_fields(self):
        plate = 'AB-12-CD'
        key = bot._record_key(1, 'PLATE', plate)
        with TemporaryDirectory() as directory, patch.object(database, 'DB_NAME', str(Path(directory) / 'test.db')):
            database.init_db()
            database.upsert_vehicle(key, {})
            for name, value in dict(make='Toyota', model='Yaris', fuel='Gasolina', variant_version='KSP211',
                                    displacement='998 cm³', first_registration='2021-06-10').items():
                database.add_event(key, None, 'Ficha documental: ' + name, None, 'CoC', value)
            msg = SimpleNamespace(reply_photo=AsyncMock(), reply_document=AsyncMock(), reply_text=AsyncMock())
            context = SimpleNamespace(user_data={'active_vehicle': ('PLATE', plate, key),
                                                 'auth_last_activity': time.monotonic()})
            protected = {'status': 'ok', 'fields': {'make': 'MarcaProtegidaTeste', 'model': 'ModeloProtegidoTeste'}}
            with patch.object(bot, 'OWNER_ID', 1), patch.object(bot.plate_lookup, 'enabled', return_value=True), \
                    patch.object(bot, '_plate_provider', AsyncMock(return_value=protected)), \
                    patch.object(bot.vehicle_photos, 'enabled', return_value=False), \
                    patch.object(bot.hs, 'collect', return_value={}), \
                    patch.object(bot.clean_dashboard, 'model_photo', return_value=None), \
                    patch.object(bot.clean_dashboard, 'render', return_value=[b'test-panel']) as render:
                await bot._report(msg, context, 'PLATE', plate, key)
            msg.reply_photo.assert_awaited_once()
            kwargs = msg.reply_photo.await_args.kwargs
            self.assertTrue(any('toyota-tech.eu' in button.url
                                for row in kwargs['reply_markup'].inline_keyboard for button in row))
            history = render.call_args.args[5]
            self.assertIn('Manutenção preventiva', sections(history['mechanical']))
            snapshot = context.user_data['pdf_snapshot']
            self.assertIn('Manutenção preventiva', snapshot['report'])
            self.assertNotIn('MarcaProtegidaTeste', snapshot['report'])
