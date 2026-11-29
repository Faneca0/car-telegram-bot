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
