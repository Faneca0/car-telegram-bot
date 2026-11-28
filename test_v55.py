import unittest
from unittest.mock import patch
import investigation_pt as ip
import clean_dashboard as cd
import vehicle_photos as vp
from test_listing_history import URL, TEXT, PLATE


def payload(text, url=URL, raw=None):
    row={'url':url,'content':text}
    if raw is not None: row['raw_content']=raw
    return {'results':[row]}


class EvidenceTests(unittest.TestCase):
    def test_new_fields(self):
        data=ip.extract([payload(TEXT+'; Cor: Azul; Caixa: Manual; Portas: 5; Cilindrada: 1598 cm³; CO2: 0 g/km')],PLATE)
        self.assertEqual(data,{'color':['Azul'],'transmission':['Manual'],'doors':[5],'engine_size':[1598],'co2':[0]})
    def test_capacity_does_not_look_like_other_plate(self):
        import listing_history as lh
        self.assertEqual(lh.extract([payload(TEXT+'; Cilindrada: 1598 cm³')],PLATE)[0]['km'],125000)
        self.assertEqual(lh.extract([payload(TEXT+'; Cilindrada: 1598 cm³; AB-34-CD')],PLATE),[])
    def test_raw_content(self):
        self.assertEqual(ip.extract([payload('nothing',raw=TEXT+'; Cor: Preto')],PLATE),{'color':['Preto']})
    def test_requires_explicit_plate_and_listing(self):
        for text,url in [(TEXT.replace('AL-31-EP','AL-31-ER')+'; Cor: Preto',URL),(TEXT.replace('Matrícula: ','')+'; Cor: Preto',URL),(TEXT+'; Cor: Preto','https://example.com/listing'),(TEXT+'; Cor: Preto; AB-34-CD',URL),(TEXT+'...Cor: Preto',URL)]:
            self.assertEqual(ip.extract([payload(text,url)],PLATE),{})
    def test_no_guess(self):
        self.assertEqual(ip.extract([payload(TEXT+'; Cor: Preto ou Azul; Caixa: Outra; Portas: 99; Cilindrada: 10 cc')],PLATE),{})
    def test_disagreement(self):
        a=ip.extract([payload(TEXT+'; Cor: Preto'),payload(TEXT+'; Cor: Azul',URL+'2')],PLATE)
        extra,conflicts=ip.compare(a,{})
        self.assertFalse(extra); self.assertIn('Azul / Preto',conflicts[0][1])
    def test_compare_normalized(self):
        extra,conflicts=ip.compare({'fuel':['Gasóleo'],'color':['Azul'],'doors':[5],'engine_size':[1598]}, {'fuel':'Diesel','color':'blue','doors':'3'})
        self.assertEqual(extra,[('Cilindrada','1598 cm³')]); self.assertEqual(conflicts,[('Portas','Indicado: 3 · Anunciado: 5')])
    def test_vin_comparison_no_external_calls(self):
        v='1HGCM82633A004352'; w='1HGCM82633A004353'
        evidence=ip.extract([payload(TEXT+'; VIN: '+v)],PLATE)
        self.assertEqual(evidence,{'vin':[v]}); self.assertEqual(ip.compare(evidence,{'vin':v}),([],[])); self.assertIn('Anunciado: '+v,ip.compare(evidence,{'vin':w})[1][0][1])
    def test_panel_only_positive_rows(self):
        fields={'make':'Audi','model':'A1'}; photos={'status':'ok','technical_evidence':{'color':['Azul'],'doors':[5]}}
        b=cd.blocks(fields,{},'',{'status':'ok','fields':{'doors':3}},photos=photos)
        titles={x['title']:x for x in b}
        self.assertEqual(titles['Características anunciadas']['rows'],[('Cor','Azul')]); self.assertIn('não confirmada',titles['Características anunciadas']['note']); self.assertIn('Anunciado: 5',str(titles['Divergências nos dados']))
        self.assertEqual(len(cd.render('AL-31-EP',fields,{},'',photos=photos)),1)
        self.assertEqual(cd.blocks(fields,{},'',photos={'status':'unavailable','technical_evidence':{'color':['Azul']}}),[])
    def test_adaptive_search_no_listing(self):
        with patch.object(vp,'search',return_value=('ok',{'results':[]})) as s:
            r=vp.collect(PLATE)
        self.assertEqual(s.call_count,4); self.assertEqual(s.call_args.args[1],'auctions'); self.assertEqual(r['technical_evidence'],{})
    def test_adaptive_search_with_listing(self):
        with patch.object(vp,'search',return_value=('ok',payload(TEXT+'; Cor: Azul'))) as s:
            r=vp.collect(PLATE)
        self.assertEqual(s.call_count,4); self.assertEqual(s.call_args.args[1],'specifications'); self.assertEqual(r['technical_evidence'],{'color':['Azul']})
    def test_partial_preserves_evidence(self):
        with patch.object(vp,'search',side_effect=[('ok',payload(TEXT+'; Cor: Azul')),('quota',{})]):
            r=vp.collect(PLATE)
        self.assertEqual(r['status'],'partial'); self.assertEqual(r['technical_evidence'],{'color':['Azul']}); self.assertEqual(r['search_count'],2)
