"""Offline tests for V4.6; no credentials or network requests required."""
import copy
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
import history_sources as hs
from visual_report import section_map, summary_text
from test_uk_registration import PAYLOAD


class HistorySummary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / 'recalls.json'
        self.env = patch.dict(os.environ, {'CARBOT_RECALL_CATALOGUE':str(path)})
        self.env.start()
        self.addCleanup(self.env.stop)
        path.write_text(json.dumps({'downloaded':date.today().isoformat(),'records':[
            {'numero_fiche':'A','marque_produit':'Honda','modeles_ou_references':'Accord','motif_rappel':'Airbag','date_publication':'2024-01-01'},
            {'numero_fiche':'B','marque_produit':'Honda','modeles_ou_references':'Civic','motif_rappel':'Outro','date_publication':'2024-01-01'}]}))
        self.mot = hs.mot_normalize(PAYLOAD, None)
        self.mot['lookup_kind'] = 'registration'

    def test_no_vin_echo_when_missing(self):
        self.assertFalse(self.mot['vin_echo'])

    def test_local_campaigns_on_uk_report(self):
        with patch.object(hs,'request_json') as req:
            report,fields,analysis,history,events = hs.uk_mot_report('AB12CDE',self.mot)
            req.assert_not_called()
        self.assertEqual(history['recalls']['total'],1)
        self.assertIn('Airbag',section_map(report)['4'])
        self.assertIn('VIN não confirmados',section_map(report)['4'])
        self.assertNotIn('Outro',section_map(report)['4'])

    def test_counts_in_summary(self):
        report,fields,analysis,history,events = hs.uk_mot_report('AB12CDE',self.mot)
        text = summary_text('AB12CDE',fields,analysis,report,history=history)
        self.assertIn('2 testes · 1 reprovações · 2 leituras',text)
        self.assertIn('1 perigosos',text)
        self.assertIn('não diagnóstico atual',text)
        self.assertIn('Brake defect',section_map(report)['6'])

    def test_categories(self):
        for source,label in [('MAJOR','GRAVE'),('MINOR','LIGEIRO'),('ADVISORY','OBSERVAÇÃO'),('NEW','NÃO CLASSIFICADO')]:
            self.assertEqual(hs.defect_category({'type':source}),label)
        self.assertEqual(hs.defect_category({'type':'ADVISORY','dangerous':True}),'PERIGOSO')
        self.assertIsNone(hs.mot_summary({'status':'not_found'}))

    def test_truncation_is_explicit(self):
        raw=copy.deepcopy(PAYLOAD)
        raw['motTests'][1]['defects']=[{'type':'MAJOR','text':'Defect '+str(i)} for i in range(51)]
        mot=hs.mot_normalize(raw,None)
        self.assertTrue(hs.mot_summary(mot)['partial'])
        self.assertIn('Contagens limitadas','\n'.join(hs.history_lines({'mot':mot})))
        self.assertIn('Outros defeitos não apresentados','\n'.join(hs.history_lines({'mot':mot})))

if __name__ == '__main__': unittest.main()
