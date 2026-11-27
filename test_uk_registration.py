import io
import os
import unittest
from unittest.mock import patch
from PIL import Image
import history_sources as hs
from visual_report import render_dashboard, section_map, summary_text

PAYLOAD = {'registration':'AB12CDE','make':'Honda','model':'Accord','fuelType':'Petrol','engineSize':'1997','registrationDate':'2012-05-01','motTests':[
    {'completedDate':'2023-01-01','testResult':'PASSED','motTestNumber':'1','odometerValue':'10000','odometerUnit':'MI','odometerResultType':'READ','defects':[]},
    {'completedDate':'2024-01-01','testResult':'FAILED','motTestNumber':'2','odometerValue':'12000','odometerUnit':'MI','odometerResultType':'READ','defects':[{'type':'DANGEROUS','text':'Brake defect','dangerous':True}]}]}

class UKRegistration(unittest.TestCase):
    def setUp(self):
        for mock in (patch.dict(os.environ, {'DVSA_API_KEY':'fake','DVSA_ENABLED':'1','CONNECTORS_ALLOW_EXTERNAL':'1'}),patch.object(hs,'mot_token',return_value='test-token')):
            mock.start(); self.addCleanup(mock.stop)
    def lookup(self,payload=PAYLOAD):
        with patch.object(hs,'request_json',return_value=payload) as req:
            result=hs.mot_registration_lookup('ab12 cde')
            self.assertEqual(req.call_args.args[1],hs.MOT_REG_URL+'AB12CDE')
            return result
    def test_formats(self):
        self.assertEqual(hs.uk_registration('lo63 cuk'),'LO63CUK')
        for value in ('AL-31-EP','AL31EP','AB12CDE/','', 'A12BCD'):
            self.assertIsNone(hs.uk_registration(value))
    def test_success_no_vin(self):
        result=self.lookup(); self.assertEqual(result['status'],'ok'); self.assertFalse(result['vin_echo']); self.assertEqual(result['tests'][0]['km'],16093)
    def test_wrong_plate(self):
        self.assertEqual(self.lookup(dict(PAYLOAD,registration='CD12EFG'))['status'],'identity_conflict')
    def test_no_paid_or_disabled_call(self):
        with patch.dict(os.environ,{'CONNECTORS_ALLOW_EXTERNAL':'0'}),patch.object(hs,'request_json') as req:
            self.assertEqual(hs.mot_registration_lookup('AB12CDE')['status'],'disabled'); req.assert_not_called()
    def test_not_found(self):
        with patch.object(hs,'request_json',side_effect=hs.SourceError('not_found')):
            self.assertEqual(hs.mot_registration_lookup('AB12CDE')['status'],'not_found')
    def test_graph_and_details(self):
        report,fields,analysis,history,events=hs.uk_mot_report('AB12CDE',self.lookup())
        self.assertEqual(analysis['coverage']['usable_dates'],2); self.assertEqual(fields['year'],'2012'); self.assertEqual(len(events),2)
        self.assertIn('1 reprovações',section_map(report)['6']); self.assertIn('Brake defect',report); self.assertIn('PERIGOSO',report)
        self.assertNotIn('https://',report); self.assertIn('DVSA MOT',summary_text('AB12CDE',fields,analysis,report,history=history))
        png=render_dashboard('AB12CDE',fields,analysis,report,history=history)
        with Image.open(io.BytesIO(png)) as image: self.assertEqual(image.size,(1080,1560))
    def test_wrong_report_identity(self):
        report,fields,analysis,history,events=hs.uk_mot_report('CD12EFG',self.lookup())
        self.assertEqual(history['mot']['status'],'identity_conflict'); self.assertEqual(events,[]); self.assertEqual(fields,{})

if __name__=='__main__': unittest.main()