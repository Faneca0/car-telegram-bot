import unittest
from unittest.mock import patch
import listing_history as lh
import vehicle_photos as vp

PLATE='AL31EP'
URL='https://www.standvirtual.com/carros/anuncio/audi-a1-ID123.html'
TEXT='Matrícula: AL-31-EP; Preço: 8.950 €; Quilometragem: 125.000 km; Publicado em: 20/10/2025'
def row(text=TEXT,url=URL): return {'url':url,'content':text}
def extract(*rows): return lh.extract([{'results':list(rows)}],PLATE)

class ListingTests(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(extract(row()),[{'source':'Standvirtual','price':8950,'km':125000,'date':'2025-10-20','sources':[('Standvirtual',URL.replace('www.',''))]}])
    def test_wrong_plate(self):
        self.assertEqual(extract(row(TEXT.replace('AL-31-EP','AL-31-ER'))),[])
    def test_requires_label(self):
        self.assertEqual(extract(row(TEXT.replace('Matrícula: ',''))),[])
    def test_multiple_plates(self):
        self.assertEqual(extract(row(TEXT+'; outro veículo AB-34-CD')),[])
    def test_separate_blocks(self):
        self.assertEqual(extract(row('Matrícula: AL31EP...Preço: 10.000 €')),[])
    def test_not_listing(self):
        for url in ('https://standvirtual.com/carros','https://standvirtual.com.evil.org/carros/anuncio/a','http://standvirtual.com/carros/anuncio/a','https://olx.pt/ads'):
            self.assertEqual(extract(row(url=url)),[])
    def test_financing(self):
        self.assertIsNone(extract(row(TEXT+' financiamento'))[0]['price'])
    def test_ambiguous(self):
        self.assertIsNone(extract(row(TEXT+'; Preço: 10.000 €'))[0]['price'])
    def test_unlabelled_conflict(self):
        self.assertIsNone(extract(row(TEXT+"; 10.000 €"))[0]["price"])
    def test_dedupe(self):
        self.assertEqual(len(extract(row(),row(url=URL+'?tracking=1'))),1)
    def test_conflicting_duplicate(self):
        self.assertEqual(extract(row(),row(TEXT.replace('8.950','9.950'))),[])
    def test_missing_date(self):
        item=extract(row(TEXT.replace('Publicado em:', 'Matriculado em:')))[0]
        self.assertIsNone(item['date'])
        self.assertIn('Data de publicação não apurada',lh.summary({'status':'ok','listings':[item]}))
    def test_decrease(self):
        rows=extract(row(),row(TEXT.replace('125.000','100.000').replace('20/10/2025','21/10/2025'),URL+'2'))
        self.assertIn('não prova adulteração',lh.summary({'status':'ok','listings':rows}))
    def test_adaptive_within_four_calls(self):
        with patch.object(vp,'search',return_value=('ok',{'results':[row()]})) as s:
            result=vp.collect(PLATE)
        self.assertEqual(s.call_count,4)
        self.assertEqual(s.call_args.args[1],'specifications')
        self.assertEqual(len(result['listings']),1)
    def test_no_result(self):
        self.assertIn('Não significa',lh.summary({'status':'ok','listings':[]}))
        self.assertIn('indisponível',lh.summary({'status':'auth'}))
if __name__=='__main__': unittest.main()
