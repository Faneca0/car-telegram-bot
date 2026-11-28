import io, unittest
from unittest.mock import patch
from PIL import Image, ImageDraw
import plate_lookup as pl
import clean_dashboard as cd
from test_visual_lookup import FIXTURE

class Enrichment(unittest.TestCase):
    def test_documented_fields_and_units(self):
        p=pl.normalize(dict(FIXTURE, color='Black', doors=5, bodyClass='Hatchback', weight=1120, emissionClass='EURO 5', engineSize='1461 cc', co2Emissions='90 g/km', transmission='MANUAL'), 'AB12CD')
        rows=dict(cd.blocks(p['fields'],{},'',p)[0]['rows'])
        for k,v in {'Cor':'Preto','Portas':'5','Carroçaria':'Hatchback','Tara':'1120 kg','Classe Euro':'EURO 5','Cilindrada':'1461 cm³','CO₂':'90 g/km','Caixa':'Manual'}.items(): self.assertEqual(rows[k],v)
    def test_inference_and_ambiguous_variants(self):
        p=pl.normalize(dict(FIXTURE,color='unknown',doors=5,doorsOptions=[3,5],versionOptions=['A','B'],bodyClass='SUV',inferredFields=['bodyClass','engineSize']), 'AB12CD')
        for k in ('color','doors','version','body_class','engine_size'): self.assertNotIn(k,p['fields'])
    def test_inspection_status_not_invented(self):
        p=pl.normalize(dict(FIXTURE,motStatus='NotValid',motExpiryDate='2030-01-01'),'AB12CD')
        b=cd.blocks({}, {}, '',p)
        self.assertEqual(dict(b[1]['rows']),{'Estado indicado':'Não válida','Validade indicada':'01/01/2030'})
        p=pl.normalize(dict(FIXTURE,motStatus='Unknown'),'AB12CD'); self.assertNotIn('mot_status',p['fields'])
    def test_zero_and_no_unknown_fields(self):
        p=pl.normalize(dict(FIXTURE,co2Emissions='0 g/km',weight=-1,doors=0,color='não apurado'),'AB12CD')
        rows=dict(cd.blocks({}, {}, '',p)[0]['rows']); self.assertEqual(rows['CO₂'],'0 g/km')
        for k in ('Tara','Portas','Cor'): self.assertNotIn(k,rows)
    def test_price_graph_no_extra_query(self):
        p={'status':'ok','listings':[{'date':'2024-01-01','source':'OLX','price':9000,'km':100000},{'date':'2025-01-01','source':'OLX','price':8000,'km':110000}]}
        b=cd.blocks({}, {}, '',photos=p)[0]; self.assertEqual(b['price_chart'][0],'price'); self.assertEqual(b['chart'][0],'km'); self.assertNotIn('OLX',str(b))
    def test_conflicting_prices_no_chart(self):
        p={'status':'ok','listings':[{'date':'2024-01-01','price':9000},{'date':'2025-01-01','price':8000},{'date':'2025-01-01','price':8500}]}
        self.assertNotIn('price_chart',cd.blocks({}, {}, '',photos=p)[0])
    def test_no_providers_or_generic_footer(self):
        provider=pl.normalize(FIXTURE,'AB12CD')
        report='3. Avaliação de mercado\n7 750 € – 10 950 € | Mediana: 8 950 € | Comparáveis: 40\nMyCarPlate — estimativa\n5. Custos de utilização em Portugal — estimativas\nGasolina: 1,7 €/L · média diária DGEG, Portugal Continental · 2026-11-27 (hora de atualização não indicada pela série diária).'
        analysis={'timeline':[{'date':'2024-01-01','mileage':1000,'source':'SECRET_SOURCE'}], 'alerts':[{'code':'COVERAGE_GAP','message':'Lacuna'}]}
        drawn=[]; original=ImageDraw.ImageDraw.text
        def spy(self,xy,text,*args,**kwargs):
            drawn.append(str(text)); return original(self,xy,text,*args,**kwargs)
        with patch.object(ImageDraw.ImageDraw,'text',spy): cd.render('AB-12-CD',provider['fields'],analysis,report,provider)
        txt=' '.join(drawn)
        for s in ('MyCarPlate','DGEG','SECRET_SOURCE','Apenas dados disponíveis','Lacuna'): self.assertNotIn(s,txt)
        self.assertIn('preços de anúncio',txt)
    def test_photo_credit_retained_without_generic_footer(self):
        drawn=[]; original=ImageDraw.ImageDraw.text
        def spy(self,xy,text,*args,**kwargs):
            drawn.append(str(text)); return original(self,xy,text,*args,**kwargs)
        with patch.object(ImageDraw.ImageDraw,'text',spy): cd.render('AB-12-CD',{'make':'Audi','model':'A1','year':2012},{},'',model=(Image.new('RGB',(320,200)),'Foto ilustrativa do modelo','Autor / CC BY 3.0'))
        txt=' '.join(drawn); self.assertIn('Autor / CC BY 3.0',txt); self.assertIn('Foto ilustrativa',txt); self.assertNotIn('Apenas dados disponíveis',txt)

if __name__=='__main__': unittest.main()
