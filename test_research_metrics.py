import unittest

from research_metrics import credited, dossier_rows


class ResearchMetrics(unittest.TestCase):
    def test_only_explicit_numeric_credits(self):
        self.assertEqual(credited({'usage': {'credits': 1}}), 1)
        for response in ({}, {'usage': {'credits': True}}, {'usage': {'credits': '1'}}):
            self.assertIsNone(credited(response))

    def test_reused_results_do_not_increase_new_credits_or_errors(self):
        photos = {'status': 'partial', 'photos': [], 'attempts': [
            {'status': 'ok', 'credits': 1}, {'status': 'unavailable', 'credits': None},
        ]}
        history = {'vin_web': {'status': 'ok', 'attempts': [{'status': 'ok', 'credits': 1}]}}
        rows = dict(dossier_rows(3.5, {'coverage': {'usable_dates': 2}}, history, photos, plate_cached=True))
        self.assertEqual(rows['Créditos Tavily comunicados nesta consulta'], '1')
        self.assertNotIn('Operações Tavily sem confirmação de créditos', rows)
        self.assertEqual(rows['Pesquisa PT'], 'Resultados reutilizados nesta sessão')
        fresh = dict(dossier_rows(3.5, {}, history, photos))
        self.assertEqual(fresh['Créditos Tavily comunicados nesta consulta'], '2')
        self.assertEqual(fresh['Operações Tavily sem confirmação de créditos'], '1')

    def test_photo_pipeline_reports_only_fixed_counts_and_reasons(self):
        rows = dict(dossier_rows(1, {}, {}, {
            'photos': [], 'search_count': 4, 'candidate_count': 3, 'downloaded': 2,
            'checked': 1, 'no_match': 1, 'failures': 2,
            'errors': {'mime': 1, 'private response text': 1},
        }))
        self.assertEqual(rows['Imagens candidatas selecionadas'], '3')
        self.assertEqual(rows['Imagens transferidas'], '2')
        self.assertEqual(rows['Imagens verificadas'], '1')
        self.assertEqual(rows['Falhas de imagem · tipo de conteúdo'], '1')
        self.assertNotIn('private response text', str(rows))
