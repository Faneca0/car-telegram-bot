import unittest
from unittest.mock import patch, Mock
import os
import json
import investigation as i
import local_ai

class Tests(unittest.TestCase):
    def setUp(self):
        self.row={'kenteken':'AB12CD','merk':'BMW','handelsbenaming':'320D','datum_eerste_toelating':'20160512','vervaldatum_apk':'20271231','tellerstandoordeel':'Onlogisch','jaar_laatste_registratie_tellerstand':'2025'}
    def response(self, rows, status=200):
        response=Mock(status_code=status)
        response.iter_content.return_value=[json.dumps(rows).encode()]
        response.__enter__=Mock(return_value=response)
        response.__exit__=Mock(return_value=False)
        return response
    @patch('investigation._cache_get',return_value=None)
    @patch('investigation._cache_set')
    @patch('investigation.requests.get')
    @patch.dict('os.environ', {'CONNECTORS_ALLOW_EXTERNAL': '1'})
    def test_rdw_found(self, get, store, cache):
        get.return_value=self.response([self.row])
        data=i.rdw_lookup('AB-12-CD')
        self.assertTrue(data['found'])
        self.assertEqual(data['first_registration'],'2016-05-12')
        self.assertIn('ALERTA',i.rdw_report(data))
        self.assertNotIn('mileage',data)
        self.assertEqual(get.call_args.kwargs['params']['kenteken'],'AB12CD')
    @patch('investigation._cache_get',return_value=None)
    @patch('investigation._cache_set')
    @patch('investigation.requests.get')
    @patch.dict('os.environ', {'CONNECTORS_ALLOW_EXTERNAL': '1'})
    def test_rdw_empty(self,get,store,cache):
        get.return_value=self.response([])
        self.assertFalse(i.rdw_lookup('AB12CD')['found'])
    @patch('investigation.requests.get')
    def test_mismatch(self,get):
        get.return_value=self.response([dict(self.row,kenteken='XX99XX')])
        with self.assertRaises(i.ConnectorError):i._rdw_request('AB12CD')
    @patch('investigation.requests.get')
    def test_rate_limit(self,get):
        get.return_value=self.response({},429)
        with self.assertRaises(i.ConnectorError):i._rdw_request('AB12CD')
    def test_invalid(self):
        for value in ['abc','ABCDEF','123456','A/12BC','AB12CD99']:
            with self.assertRaises(ValueError):i.rdw_lookup(value)
    @patch.dict(os.environ,{'CONNECTORS_ALLOW_EXTERNAL':'0'})
    @patch('investigation.requests.get')
    def test_disabled(self,get):
        with self.assertRaises(i.ConnectorError):i.rdw_lookup('AB12CD')
        get.assert_not_called()
    def test_manual(self):
        self.assertIn('gov.uk/check-mot-history',i.portal_report('UK'))
        self.assertIn('não executadas',i.portal_report('FR'))
    def test_search(self):
        self.assertIn('%22AB-12-CD%22',i.search_links('AB-12-CD'))
        with self.assertRaises(ValueError):i.search_links('https://example.com')
    def test_cost(self):
        result=i.ownership_cost(['15000','6','1,70','150','500'])
        self.assertIn('2 180,00 €',result)
        self.assertIn('181,67 €',result)
    def test_invalid_cost(self):
        for v in ['-1','NaN','Infinity','1e9','0']:
            with self.assertRaises(ValueError):i.ownership_cost(['15000',v,'1.7','150','500'])
    def test_invalid_date(self):
        self.assertIsNone(i._rdw_date('20260231'))
    @patch('local_ai.MODEL','qwen:cloud')
    @patch('local_ai.requests.Session')
    @patch.dict('os.environ', {'LOCAL_AI_ENABLED': '1'})
    def test_no_cloud(self, session):
        with self.assertRaises(local_ai.AnalyzerError):local_ai.ask_local('test',{})
        session.assert_not_called()

if __name__=='__main__':unittest.main()
