import unittest
from unittest.mock import patch, MagicMock
import json
from datetime import date
from analyzer import analyze_detailed, AnalyzerError
from automatic_report import build_auto_report, parse_profile, PROFILE
import local_ai

class Tests(unittest.TestCase):
    def test_plate_no_data(self):
        with patch('automatic_report.estimate_market') as market, patch('automatic_report._recall_summary') as recalls:
            text, fields=build_auto_report('AB-12-CD','PLATE',{},analyze_detailed([],expected_plate='AB-12-CD'),[])
            market.assert_not_called(); recalls.assert_not_called()
            self.assertIn('INDETERMINADO', text); self.assertIn('Marca: não identificado',text)
            self.assertIn('Não verificados automaticamente',text); self.assertFalse(fields)
    @patch('automatic_report._recall_summary',return_value='Consulta EUA; não confirma aplicação ao VIN.')
    @patch('automatic_report.estimate_market',return_value={'found':True,'low':7990,'median':8300,'high':9980,'comps':5,'rough':True})
    @patch.dict('os.environ', {'CONNECTORS_ALLOW_EXTERNAL': '1'})
    def test_complete(self, market, recall):
        profile=parse_profile(['Renault','Clio','2015','118000','8900','1.5 dCi'])
        text, fields=build_auto_report('AB-12-CD','PLATE',{PROFILE:profile},analyze_detailed([]),[])
        market.assert_called_once_with('Renault','Clio',2015,118000)
        recall.assert_called_once_with('Renault','Clio','2015')
        self.assertIn('8 300 €',text); self.assertIn('dentro',text); self.assertIn('não verificado',text)
    @patch('automatic_report._recall_summary')
    @patch('automatic_report.estimate_market')
    def test_conflicting_specs(self, market, recall):
        profile=parse_profile(['Renault','Clio','2015','118000'])
        text,_=build_auto_report('AB-12-CD','PLATE',{PROFILE:profile,'make':'Ford'},analyze_detailed([]),[])
        self.assertIn('Divergência',text); market.assert_not_called(); recall.assert_not_called()
    @patch('automatic_report._recall_summary',side_effect=ValueError('invalid'))
    @patch('automatic_report.estimate_market',side_effect=ValueError('invalid'))
    @patch.dict('os.environ', {'CONNECTORS_ALLOW_EXTERNAL': '1'})
    def test_partial_failure(self, market, recall):
        profile=parse_profile(['Renault','Clio','2015','118000'])
        text,_=build_auto_report('AB-12-CD','PLATE',{PROFILE:profile},analyze_detailed([]),[])
        self.assertIn('Avaliação indisponível',text); self.assertIn('Verificações antes da compra',text)
    def test_invalid_profile(self):
        for v in ('-100','1000001','x'):
            with self.assertRaises(ValueError): parse_profile(['Renault','Clio','2015',v])
    def test_missing_profile_values(self):
        self.assertIsNone(parse_profile(['Renault','Clio','-','-','-'])['km'])
    @patch('automatic_report._recall_summary',return_value='Nota')
    @patch('automatic_report.estimate_market',return_value={'found':False,'comps':0})
    @patch.dict('os.environ', {'CONNECTORS_ALLOW_EXTERNAL': '1'})
    def test_use_recent_document(self, market, recall):
        analysis=analyze_detailed([]); analysis['timeline']=[{'date':date.today().isoformat(),'mileage':120000,'verified':False}]
        text,_=build_auto_report('AB-12-CD','PLATE',{'make':'Renault','model':'Clio','year':'2015'},analysis,[])
        market.assert_called_once_with('Renault','Clio',2015,120000); self.assertIn('não necessariamente a atual',text)
    @patch('local_ai.requests.Session')
    @patch.dict('os.environ', {'LOCAL_AI_ENABLED': '1'})
    def test_stream(self, session):
        response=session.return_value.__enter__.return_value.post.return_value.__enter__.return_value
        response.status_code=200
        response.iter_lines.return_value=[json.dumps({'message':{'content':'O'},'done':False}).encode(),json.dumps({'message':{'content':'K'},'done':True}).encode()]
        self.assertEqual(local_ai.ask_local('test',{}),'OK')
        self.assertTrue(session.return_value.__enter__.return_value.post.call_args.kwargs['json']['stream'])
    @patch('local_ai.requests.Session')
    @patch.dict('os.environ', {'LOCAL_AI_ENABLED': '1'})
    def test_404(self, session):
        response=session.return_value.__enter__.return_value.post.return_value.__enter__.return_value; response.status_code=404
        with self.assertRaisesRegex(AnalyzerError,'não encontrado'):local_ai.ask_local('test',{})
    @patch('local_ai.requests.Session')
    @patch.dict('os.environ', {'LOCAL_AI_ENABLED': '1'})
    def test_incomplete(self, session):
        response=session.return_value.__enter__.return_value.post.return_value.__enter__.return_value; response.status_code=200
        response.iter_lines.return_value=[b'{"message":{"content":"test"},"done":false}']
        with self.assertRaisesRegex(AnalyzerError,'incompleta'):local_ai.ask_local('test',{})
if __name__=='__main__':unittest.main()