from datetime import date
from unittest import TestCase

import assisted_history
import clean_dashboard
import odometer_evidence
import mechanical_catalogue
from contextlib import closing
import pdf_report


def reading(day, km):
    return {'date': day, 'mileage': km, 'source': 'Car-Pass', 'method': 'pdf_text',
            'identity_matched': True}


class V9EvidenceTests(TestCase):
    def test_usage_keeps_evidence_boundaries(self):
        points = [reading('2023-01-01', 100000), reading('2024-01-01', 120000)]
        analysis = {'odometer_evidence': points}
        amounts = dict(odometer_evidence.usage(analysis, {}, today=date(2026, 11, 30)))
        self.assertIn('20 013 km/ano', amounts['Média anualizada no intervalo'])
        points.append(reading('2024-01-01', 130000))
        amounts = dict(odometer_evidence.usage(analysis, {}, today=date(2026, 11, 30)))
        self.assertNotIn('Média anualizada no intervalo', amounts)
        self.assertNotIn('130 000', str(amounts))
        self.assertEqual(odometer_evidence.usage(analysis, {'identity_conflict': True}), [])

    def test_official_links_match_independent_origins_and_export(self):
        checks = assisted_history.checks('PLATE', [('País de proveniência', 'França')])
        self.assertEqual(len(checks), 4)
        self.assertEqual(assisted_history.checks('VIN', []), [])
        blocks = clean_dashboard.independent_pdf_blocks({}, {'assisted_checks': checks}, {})
        prepared = pdf_report.blocks_text(blocks)
        self.assertIn('Matrículas canceladas', prepared)
        self.assertIn('HistoVec', prepared)
        self.assertNotIn('Itália', prepared)


    def test_real_ademe_archive_reference(self):
        with closing(mechanical_catalogue.connect()) as db:
            rows = mechanical_catalogue.archive_matches(db, 'alfa romeo', '159', '939AXN1B52C')
            self.assertTrue(any(row['kw'] == 147 and row['cnit'] == 'M10ALFVP000G340' for row in rows))
            self.assertEqual(mechanical_catalogue.archive_matches(db, 'alfa romeo', 'giulietta', '939AXN1B52C'), [])


class V9InstallerTests(TestCase):
    def test_divergent_local_branch_is_preserved_and_integrated(self):
        import subprocess
        import tempfile
        from pathlib import Path

        installer = Path(__file__).parent.resolve() / 'deploy' / 'install-v9.sh'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            repo = path / 'repo'
            repo.mkdir()

            def run(*cmd):
                return subprocess.check_output(cmd, cwd=repo, stderr=subprocess.STDOUT, text=True).strip()

            run('git', 'init', '-q')
            run('git', 'symbolic-ref', 'HEAD', 'refs/heads/production')
            run('git', 'config', 'user.name', 'Test')
            run('git', 'config', 'user.email', 'test@example.test')
            (repo / 'base').write_text('base')
            run('git', 'add', '.')
            run('git', 'commit', '-qm', 'base')
            run('git', 'switch', '-qc', 'codex/carbot-v9')
            deploy = repo / 'deploy'
            deploy.mkdir()
            (deploy / 'update-ubuntu.sh').write_text(
                '#!/bin/bash\nset -e\ngit -C "$1" show "$3:local"\n'
            )
            run('git', 'add', '.')
            run('git', 'commit', '-qm', 'release')
            bundle = str(path / 'v9.bundle')
            run('git', 'bundle', 'create', bundle, 'refs/heads/codex/carbot-v9')
            run('git', 'switch', '-q', 'production')
            (repo / 'local').write_text('local-only-config-marker')
            run('git', 'add', '.')
            run('git', 'commit', '-qm', 'local')
            old = run('git', 'rev-parse', 'HEAD')
            self.assertIn('local-only-config-marker',
                          run('bash', str(installer), bundle, str(repo), 'carbot.service'))
            self.assertEqual(run('git', 'rev-parse', 'HEAD'), old)
            self.assertEqual(run('git', 'status', '--porcelain'), '')


class V9ExpandedReportsTests(TestCase):
    def test_next_service_uses_documented_baseline(self):
        from buyer_checks import maintenance_forecast
        plan = {'months': 12, 'km': 20000}
        today = date(2026, 11, 30)
        service = (date(2026, 4, 30), 65000)
        forecast = maintenance_forecast(plan, service, 77000, today)
        self.assertIn('30/04/2027', forecast)
        self.assertIn('limiar 85 000 km', forecast)
        self.assertEqual(maintenance_forecast(plan, service, 64000, today), '')

    def test_mileage_unit_hint_never_replaces_disputed_values(self):
        analysis = {'odometer_evidence': [reading('2023-01-01', 90000),
                                          reading('2024-01-01', 100000),
                                          reading('2024-01-01', 160934)]}
        amounts = dict(odometer_evidence.usage(analysis, {}))
        self.assertIn('Possível divergência de unidade', amounts)
        self.assertIn('365 dias', amounts['Maior intervalo sem leitura documental intermédia'])
        self.assertNotIn('Média anualizada no intervalo', amounts)

    def test_motorcycle_checklist_requires_coherent_type(self):
        import evidence_report
        photos = {'status': 'ok', 'technical_evidence': {'vehicle_type': ['Motociclo']}}
        self.assertEqual(len(evidence_report.assessment({}, {}, photos)['motorcycle_checks']), 4)
        self.assertEqual(evidence_report.assessment({}, {'identity_conflict': True}, photos)['motorcycle_checks'], [])
        photos['technical_evidence']['vehicle_type'].append('Automóvel')
        self.assertEqual(evidence_report.assessment({}, {}, photos)['motorcycle_checks'], [])

    def test_damage_checklist_distinguishes_claims_from_visual_hints(self):
        import evidence_report
        history = {
            'auction': {'status': 'ok', 'lots': [{'damage': 'Flood', 'loss': 'Total Loss'}]},
            'vin_web': {'status': 'ok', 'records': [{'damage': 'Inundação'}]},
            'visual': {'status': 'ok', 'rows': [('Chassis', 'Dano estrutural')]},
        }
        checks = dict(evidence_report.assessment({}, history, {})['damage_checks'])
        self.assertIn('Arquivo de leilões, Pesquisa pública por VIN', checks['Inundação · declaração'])
        self.assertIn('Pedir a declaração', checks['Perda total · declaração'])
        self.assertNotIn('Danos estruturais · declaração', checks)
        history['identity_conflict'] = True
        self.assertEqual(evidence_report.assessment({}, history, {})['damage_checks'], [])

    def test_quality_requires_independent_official_association(self):
        import evidence_report
        history = {'mot': {'status': 'ok', 'tests': [{'date': '2024-01-01'}], 'vin_echo': False}}
        self.assertEqual(evidence_report.evidence_levels({}, history, {}), [])
        history['mot']['vin_echo'] = True
        photos = {'status': 'partial', 'listings': [{'km': 100000}]}
        review = evidence_report.assessment({}, history, photos)
        self.assertEqual([label for label, _ in review['evidence_levels']],
                         ['Fonte oficial · DVSA', 'Declaração comercial'])
        self.assertIn('Qualidade das evidências', [title for title, _, _ in evidence_report.sections(review)])

    def test_registration_journey_distinguishes_first_country_and_provenance(self):
        import evidence_report
        history = {'document_specs': [('País da primeira matrícula', 'Alemanha'),
                                      ('País de proveniência', 'Bélgica'),
                                      ('Primeira matrícula', '2022-01-01'),
                                      ('Matrícula portuguesa desde', '2023-01-01')]}
        photos = {'status': 'ok', 'technical_evidence': {'origin': ['Nacional'],
                                                        'origin_country': ['França']}}
        rows = dict(evidence_report.assessment({}, history, photos)['provenance_checks'])
        self.assertIn('365 dias', rows['Intervalo entre matrículas documentadas'])
        self.assertIn('Bélgica', rows['Proveniência anunciada divergente'])
        self.assertIn('Alemanha', rows['Origem anunciada por esclarecer'])
        self.assertIn('Países indicados em etapas diferentes', rows)
        history['identity_conflict'] = True
        self.assertEqual(evidence_report.assessment({}, history, photos)['provenance_checks'], [])

    def test_accident_history_links_only_later_independent_vin_listing(self):
        import evidence_report
        history = {'auction': {'status': 'ok', 'lots': [
            {'date': '2024-01-01', 'damage': 'Flood', 'platform': 'Copart'},
        ]}, 'vin_web': {'status': 'ok', 'records': [
            {'date': '2023-12-01', 'category': 'Anúncio', 'url': 'https://www.mobile.de/car/old'},
            {'date': '2024-01-04', 'category': 'Anúncio', 'url': 'https://www.mobile.de/car/new',
             'km': 37000, 'price_eur': 6000},
        ]}}
        rows = dict(evidence_report.assessment({}, history, {})['accident_history'])
        self.assertIn('Flood', rows['Dano declarado · arquivo de leilão'])
        self.assertIn('3 dias', rows['Reaparecimento em anúncio por VIN'])
        self.assertIn('37 000 km anunciados', rows['Reaparecimento em anúncio por VIN'])
        self.assertIn('Reparação por esclarecer', rows)
        history['identity_conflict'] = True
        self.assertEqual(evidence_report.assessment({}, history, {})['accident_history'], [])

    def test_historical_clio_candidates_retain_distinct_homologated_figures(self):
        import mechanical_catalogue
        from contextlib import closing
        with closing(mechanical_catalogue.connect()) as index:
            results = mechanical_catalogue.archive_candidates(index, 'renault', 'clio', 'diesel', 66)
        self.assertIn((3.1, 82), {(item['consumption'], item['co2']) for item in results})
        self.assertIn((3.5, 90), {(item['consumption'], item['co2']) for item in results})

    def test_pdf_text_retains_independent_vpic_and_source_failures(self):
        import io
        from pypdf import PdfReader
        import clean_dashboard
        import pdf_report

        history = {'vpic': {'status': 'ok', 'specs': {'make': 'Renault', 'model': 'Clio'}},
                   'mot': {'status': 'timeout'}, 'auction': {'status': 'missing_credentials'},
                   'provider': {'fields': {'vin': 'PROTEGIDO'}}}
        blocks = clean_dashboard.independent_pdf_blocks({}, history, {})
        data = pdf_report.render_pdf('TESTE', pdf_report.blocks_text(blocks))
        text = '\n'.join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)
        for expected in ('Renault', 'Clio', 'credenciais em falta', 'tempo de resposta excedido'):
            self.assertIn(expected, text)
        self.assertNotIn('PROTEGIDO', text)

    def test_exact_archive_variant_supplies_a_labelled_consumption_scenario(self):
        from datetime import date
        from finance_report import energy

        rows, cost = energy({'make': 'Alfa Romeo', 'model': '159',
                             'fuel': 'Gasolina', 'variant_version': '939AXN1B52C',
                             'fuel_tariff': '2 €/L'}, date(2026, 12, 1))
        self.assertIn('ADEME 2015', str(rows))
        self.assertEqual(cost, 2340)
