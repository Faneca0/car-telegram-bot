import io, unittest, time
from unittest.mock import patch, AsyncMock
from PIL import Image
import clean_dashboard as cd
import test_audit
import bot

class Dashboard(unittest.TestCase):
    def test_no_empty_topics(self):
        report='3. Avaliação de mercado\nSem avaliação\n5. Custos de utilização — cenário ilustrativo\n15 000 km/ano\n6. Acidentes\nNão apurado'
        self.assertEqual(cd.blocks({}, {'alerts':[{'code':'LIMITED_COVERAGE','message':'Menos de duas datas'}]},report,history={'mot':{'status':'not_found'},'recalls':{'status':'ok','records':[]}},photos={'status':'ok','photos':[],'listings':[]}),[])
    def test_identity_market(self):
        p={'status':'ok','fields':{'fuel':'Petrol','engine_size':1600,'co2':0,'power_hp':86,'first_registration':'2012-06-01'}}
        report='3. Avaliação de mercado\n7 750 € – 10 950 € | Mediana: 8 950 € | Comparáveis: 40\nMyCarPlate — estimativa'
        blocks=cd.blocks({'make':'Audi','model':'A1','year':2012},{},report,p)
        self.assertEqual([b['title'] for b in blocks],['Ficha técnica','Mercado']); self.assertIn(('CO₂','0 g/km'),blocks[0]['rows']); self.assertEqual(blocks[1]['chart'],('range',7750,8950,10950))
    def test_real_readings_and_declared(self):
        a={'timeline':[{'date':'2023-01-01','mileage':130000,'source':'IPO','verified':True},{'date':'2024-01-01','mileage':120000,'source':'documento'}], 'alerts':[{'code':'MILEAGE_ROLLBACK','message':'Recuo de 10000 km'}]}
        b=cd.blocks({},a,''); self.assertEqual([x['title'] for x in b],['Quilometragem','Inconsistências']); self.assertEqual(b[0]['chart'][0],'km'); self.assertIn('não verificada',b[0]['rows'][1][1])
    def test_costs_only_actual(self):
        report='5. Custos de utilização em Portugal — estimativas\nGasolina: 1,7 €/L · média diária DGEG, Portugal Continental · 2026-11-27 (hora de atualização não indicada pela série diária).\n• 6 L/100 km: 1 530 € /ano · 127,50 € /mês.\nIUC: não apurado'
        b=cd.blocks({}, {}, report); self.assertEqual(b[0]['title'],'Custos estimados'); self.assertEqual(len(b[0]['rows']),2); self.assertNotIn('IUC: não apurado',str(b))
    def test_photos_and_listings(self):
        buf=io.BytesIO(); Image.new('RGB',(100,60),'blue').save(buf,'JPEG')
        p={'status':'ok','photos':[{'data':buf.getvalue(),'source':'example.com'}],'listings':[{'date':'2024-01-01','source':'OLX','km':130000,'price':9500},{'date':'2025-01-01','source':'OLX','km':120000,'price':8500}]}
        b=cd.blocks({}, {}, '',photos=p); self.assertEqual([x['title'] for x in b],['Anúncios e preços','Fotografias públicas']); self.assertIn('não prova adulteração',str(b[0])); self.assertEqual(len(b[1]['images']),1)
    def test_model_photo_fixed_url(self):
        buf=io.BytesIO(); Image.new('RGB',(100,60),'blue').save(buf,'JPEG')
        with patch.dict('os.environ',{'CONNECTORS_ALLOW_EXTERNAL':'1'}),patch('vehicle_photos.download_image',return_value=buf.getvalue()) as get:
            pic=cd.model_photo({'make':'Audi','model':'A1','year':2012,'vin':'SECRET','plate':'SECRET'})
            self.assertIn('não é este veículo',pic[1]); self.assertEqual(get.call_args.args[0],'https://upload.wikimedia.org/wikipedia/commons/e/e1/Audi_A1_1.4_T_Front.JPG'); self.assertIsNone(cd.model_photo({'make':'Audi','model':'A1','year':2020})); self.assertEqual(get.call_count,1)
    def test_png_and_pages(self):
        fields={'make':'Audi','model':'A1','year':2012}
        pages=cd.render('AL-31-EP',fields,{},''); self.assertEqual(len(pages),1)
        for p in pages:
            with Image.open(io.BytesIO(p)) as im: self.assertEqual(im.format,'PNG'); self.assertLessEqual(sum(im.size),10000)
        events=[{'date':'2024-01-01','mileage':1000+i,'source':'Registo'} for i in range(100)]
        pages=cd.render('AL-31-EP',fields,{'timeline':events},''); self.assertGreater(len(pages),1)
        for p in pages:
            with Image.open(io.BytesIO(p)) as im: self.assertLessEqual(sum(im.size),10000)

class Flow(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_audit.Flow.asyncSetUp
    update=test_audit.Flow.update
    async def test_collect_before_photo_and_no_text(self):
        u=self.update('AB-12-CD'); u.message.reply_photo=AsyncMock()
        with patch('bot.vehicle_photos.enabled',return_value=True),patch('bot.vehicle_photos.collect',return_value={'status':'ok','listings':[{'source':'OLX','price':9000,'km':None,'date':None}]}) as collect,patch('bot.clean_dashboard.render',wraps=cd.render) as render,patch('bot.clean_dashboard.model_photo',return_value=None),patch('bot.generate_local_vehicle_brief') as ai:
            await bot.handle_text(u,self.ctx); collect.assert_called_once(); ai.assert_not_called(); self.assertEqual(render.call_args.args[6]['listings'][0]['price'],9000); u.message.reply_photo.assert_awaited_once(); u.message.reply_text.assert_not_awaited(); self.assertNotIn('report_view',self.ctx.user_data)
            await bot.handle_text(u,self.ctx); collect.assert_called_once()

class Catalogue(unittest.TestCase):
    def test_independent_exact_catalogue(self):
        import model_catalogue as m
        b=lambda label,make,id: {'label':{'value':label},'manufacturerLabel':{'value':make},'model':{'value':'http://www.wikidata.org/entity/'+id},'image':{'value':'http://commons.wikimedia.org/wiki/Special:FilePath/Test.jpg'}}
        data={'results':{'bindings':[b('Audi A1','Audi','Q1'),b('Ford Focus','Ford','Q2'),b('Ford Focus','Ford','Q3')]}}
        self.assertEqual(m.parse(data),{'audi:a1':'Test.jpg'}); self.assertNotIn('AL-31-EP',m.QUERY)
    def test_catalogue_rejects_unlicensed(self):
        import model_catalogue as m
        from pathlib import Path
        import tempfile, json
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'models.json'; p.write_text(json.dumps({'audi:a1':'Test.jpg'}))
            with patch.object(m,'path',return_value=p),patch.dict('os.environ',{'CONNECTORS_ALLOW_EXTERNAL':'1'}),patch.object(m,'get',return_value={'query':{'pages':[{'imageinfo':[{'extmetadata':{'LicenseShortName':{'value':'nonfree'}}}]}]}}) as get,patch('vehicle_photos.download_image') as dl:
                self.assertIsNone(m.lookup({'make':'Audi','model':'A1','plate':'SECRET'})); dl.assert_not_called(); self.assertEqual(get.call_args.args[1]['titles'],'File:Test.jpg')

class OtherEvidence(unittest.TestCase):
    def test_history_and_mechanics(self):
        history={'mot':{'status':'ok','tests':[{'date':'2024-02-01','result':'FAILED','km':12345,'defects':[{'type':'MAJOR','text':'Brake defect'}]}]},'recalls':{'status':'ok','total':1,'records':[{'id':'A1','reason':'Airbag','date':'2024-02-01'}]},'auction':{'status':'ok','lots':[{'date':'2024-01-01','platform':'Copart','damage':'Front end'}],'sales':[]},'documents':['• Seguro · data não apurada · Documento']}
        report='7. Verificações antes da compra\n• Possível família PureTech — desgaste documentado.\n  Fonte: Stellantis.\nVerificações preventivas (não são falhas documentadas):\n• conselho genérico'
        b=cd.blocks({}, {},report,history=history); self.assertEqual([x['title'] for x in b],['Campanhas possíveis','Leilões e danos declarados','Inspeções britânicas','Documentos associados','Mecânica · problemas documentados']); self.assertNotIn('conselho genérico',str(b)); self.assertIn('Brake defect',str(b))
    def test_ocr_image_in_header(self):
        buf=io.BytesIO(); Image.new('RGB',(100,60),'blue').save(buf,'JPEG')
        pages=cd.render('AL-31-EP',{'make':'Audi','model':'A1'}, {},'',photos={'status':'ok','photos':[{'data':buf.getvalue(),'source':'example.com'}]}); self.assertEqual(len(pages),1)
        with Image.open(io.BytesIO(pages[0])) as im: self.assertEqual(im.format,'PNG')

if __name__=='__main__': unittest.main()
