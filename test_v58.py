"""Offline V5.8 regressions; no live queries or paid usage."""
import io,json,os,tempfile,unittest,time
from pathlib import Path
from datetime import date
from unittest.mock import patch,AsyncMock
from PIL import Image
import test_audit
import database as db
import connectors as c
import history_sources as hs
import purchase_intel as pi
import clean_dashboard as cd
import bot
VIN='1HGCM82633A004352'; OTHER='1HGCM82633A004353'; PLATE='AB-12-CD'

def png():
    b=io.BytesIO(); Image.new('RGB',(150,100),'gray').save(b,'PNG'); return b.getvalue()

class Decoder(unittest.TestCase):
    def test_extended_mapping(self):
        with patch.object(c,'_cache_get',return_value=None),patch.object(c,'_cache_set'),patch.object(c,'_get_json',return_value={'Results':[{'VIN':VIN,'ErrorCode':'0','Make':'HONDA','Model':'Accord','ModelYear':'2003','DisplacementCC':'2400','Doors':'4','Seats':'5','EngineHP':'160','DriveType':'FWD/Front-Wheel Drive','Trim':'EX','EngineCylinders':'4'}]}):
            s=c._decode_vin(VIN)['specs']; self.assertEqual((s['engine_size'],s['doors'],s['seats'],s['power_hp'],s['version'],s['cylinders']),(2400,4,5,160,'EX',4))
    def test_decoder_disabled_and_bad_vin(self):
        with patch.dict(os.environ,{'CARBOT_VIN_DECODE':'0'}),patch.object(c,'_decode_vin') as q:
            self.assertEqual(pi.decode(VIN)['status'],'disabled'); q.assert_not_called()
        with patch.dict(os.environ,{'CARBOT_VIN_DECODE':'1','CONNECTORS_ALLOW_EXTERNAL':'1'}),patch.object(c,'_decode_vin') as q:
            self.assertEqual(pi.decode('WRONG')['status'],'no_identity'); q.assert_not_called()
    def test_valid_independent_route(self):
        with patch.dict(os.environ,{'CARBOT_VIN_DECODE':'1','CONNECTORS_ALLOW_EXTERNAL':'1'}),patch.object(pi,'decode',return_value={'status':'ok','specs':{'make':'Honda'}}) as d,patch.object(hs,'recall_candidates',return_value={}),patch.object(hs,'auction_lookup',return_value={}),patch.object(hs,'mot_lookup',return_value={}),patch('vin_international.lookup',return_value={}):
            h=hs.collect(VIN,'Honda','Accord',owner=True); self.assertEqual(h['vpic']['status'],'ok'); d.assert_called_once_with(VIN)
    def test_no_provider_vin_or_conflict_to_decoder(self):
        with patch.dict(os.environ,{'CARBOT_VIN_DECODE':'1'}),patch.object(pi,'decode') as d,patch.object(hs,'recall_candidates',return_value={}):
            vin,conf=hs.independent_vin('PLATE',PLATE,{},[],{'fields':{'vin':VIN}}); hs.collect(vin,None,None,owner=True,conflict=conf)
            hs.collect(VIN,None,None,owner=True,conflict=True); hs.collect(VIN,None,None,owner=False); d.assert_not_called()
    def test_decoder_rows_do_not_overwrite(self):
        h={'status':'ok','specs':{'make':'Honda','year':'2003','fuel':'Diesel','doors':4,'plant_country':'Japan'}}; baseline={'make':'Honda','year':'2004','fuel':'Gasolina','doors':4}
        rows,conflicts=pi.technical_rows(h,baseline); self.assertIn(('Ano-modelo','2003'),rows); self.assertEqual([x[0] for x in conflicts],['Combustível']); self.assertEqual(baseline['fuel'],'Gasolina')
    def test_technical_data_absent_hidden(self):
        self.assertEqual(cd.blocks({}, {}, '', history={'vpic':{'status':'not_found'}}),[])
    def test_conflicting_identity_hides_decoded_data(self):
        b=cd.blocks({}, {}, '',history={'identity_conflict':True,'vpic':{'status':'ok','specs':{'make':'Honda','fuel':'Diesel'}}}); self.assertNotIn('Características pelo VIN',str(b))

class Archive(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); p=patch.object(db,'DB_NAME',str(Path(self.tmp.name)/'db.sqlite')); p.start(); self.addCleanup(p.stop); db.init_db(); db.upsert_vehicle('a',{}); db.upsert_vehicle('b',{})
    def test_personal_persistence_dedup_scope_delete(self):
        self.assertTrue(pi.record_observation('a','2024-01-01',120000,9900)); self.assertFalse(pi.record_observation('a','2024-01-01',120000,9900)); db.init_db(); self.assertEqual(pi.observations('a'),[{'date':'2024-01-01','km':120000,'price':9900}]); self.assertEqual(pi.observations('b'),[]); self.assertEqual(pi.delete_observations('a'),1); self.assertEqual(pi.observations('a'),[])
    def test_invalid_personal_values(self):
        for d,k,p in [('2099-01-01',10,10),('2024-01-01',-1,10),('2024-01-01',True,None),('2024-01-01',None,None)]:
            with self.subTest(d=d,k=k,p=p),self.assertRaises(ValueError): pi.record_observation('a',d,k,p)
    def test_archive_disabled(self):
        with patch.dict(os.environ,{'CARBOT_ARCHIVE_PUBLIC_FACTS':'0','CARBOT_ARCHIVE_MOT':'0'}): self.assertEqual(pi.archive_facts('a',VIN,{},{}),[])
    def test_archive_vin_isolation(self):
        with patch.dict(os.environ,{'CARBOT_ARCHIVE_PUBLIC_FACTS':'1','CARBOT_ARCHIVE_MOT':'0'}):
            h={'vin_web':{'status':'ok','records':[{'date':'2024-01-01','km':130000,'price_eur':8000,'url':'https://secret','data':'SECRET'}]}}
            self.assertEqual(pi.archive_facts('a',VIN,{},h),[])
            a=pi.archive_facts('a',VIN,{},{}); self.assertEqual(a,[{'source':'Registo público por VIN','date':'2024-01-01','km':130000,'price':8000}]); self.assertEqual(pi.archive_facts('b',VIN,{},{}),[]); self.assertEqual(pi.archive_facts('a',OTHER,{},{}),[]); self.assertEqual(pi.archive_facts('a',VIN,{}, {'identity_conflict':True}),[]); self.assertEqual(pi.delete_observations('a'),1)
    def test_national_archive_requires_corroborated_vin(self):
        with patch.dict(os.environ,{'CARBOT_ARCHIVE_PUBLIC_FACTS':'1','CARBOT_ARCHIVE_MOT':'0'}):
            p={'status':'ok','listings':[{'date':'2024-01-01','km':130000}]}; pi.archive_facts('a',VIN,p,{}); self.assertEqual(pi.archive_facts('a',VIN,{},{}),[]); p['public_vins']=[VIN]; pi.archive_facts('a',VIN,p,{}); self.assertEqual(len(pi.archive_facts('a',VIN,{},{})),1)
    def test_mot_requires_echo(self):
        with patch.dict(os.environ,{'CARBOT_ARCHIVE_PUBLIC_FACTS':'0','CARBOT_ARCHIVE_MOT':'1'}):
            h={'mot':{'status':'ok','tests':[{'date':'2024-01-01','km':150000}], 'vin_echo':False}}; pi.archive_facts('a',VIN,{},h); self.assertEqual(pi.archive_facts('a',VIN,{},{}),[]); h['mot']['vin_echo']=True; pi.archive_facts('a',VIN,{},h); self.assertEqual(len(pi.archive_facts('a',VIN,{},{})),1)
    def test_archive_card(self):
        b=cd.blocks({}, {}, '',history={'personal_observations':[{'date':'2023-01-01','km':140000,'price':9900},{'date':'2024-01-01','km':120000,'price':9000}]}); self.assertIn('Descida',str(b)); self.assertEqual(b[0]['chart'][0],'km'); self.assertEqual(b[0]['price_chart'][0],'price')

class Documents(unittest.TestCase):
    def test_dua_photo_explicit_identity(self):
        p=pi.document_photo(png(),f'A. {PLATE}\nE. {VIN}','PLATE',PLATE); self.assertEqual(p['doc_evidence']['vin'],VIN)
    def test_wrong_plate_and_multiple_vins(self):
        for text in (f'A. ZZ-99-ZZ\nE. {VIN}',f'A. {PLATE}\nE. {VIN}\nVIN: {OTHER}',f'E. {VIN}'):
            self.assertIsNone(pi.document_photo(png(),text,'PLATE',PLATE))
    def test_dated_document_mileage(self):
        p=pi.document_photo(png(),f'Matrícula: {PLATE}\nData de inspeção: 12/05/2024\nQuilometragem: 120000 km\nPróxima revisão: 150000 km','PLATE',PLATE); self.assertEqual([(e['date'],e['mileage']) for e in p['events']],[('2024-05-12',120000)])

class Vision(unittest.TestCase):
    def test_allowlist_no_hallucinated_certification(self):
        p={'vehicle_visible':True,'observations':[{'zone':'front','type':'dent','visibility':'clear'},{'zone':'front','type':'dent','visibility':'clear'},{'zone':'rear','type':'structural damage','visibility':'clear'},{'zone':'left','type':'scratch','visibility':'unclear'}]}; self.assertEqual(pi.visual_normalize(p),[('Frente','Possível amolgadela')]); self.assertEqual(pi.visual_normalize(dict(p,vehicle_visible=False)),[])
    def test_model_local_only_and_disabled(self):
        with patch.dict(os.environ,{'CARBOT_VISION_ENABLED':'0'}),patch.object(pi.requests,'Session') as s: self.assertEqual(pi.visual_inspect(png())['status'],'disabled'); s.assert_not_called()
        with patch.dict(os.environ,{'CARBOT_VISION_ENABLED':'1'}),patch.object(pi.requests,'Session') as s:
            session=s.return_value.__enter__.return_value; r=session.post.return_value.__enter__.return_value; r.status_code=200; r.iter_content.return_value=[json.dumps({'done':True,'message':{'content':json.dumps({'vehicle_visible':True,'observations':[{'zone':'front','type':'dent','visibility':'clear'}]})}}).encode()]; self.assertEqual(pi.visual_inspect(png())['rows'],[('Frente','Possível amolgadela')]); self.assertEqual(session.post.call_args.args[0],'http://127.0.0.1:11434/api/chat'); self.assertFalse(session.post.call_args.kwargs['allow_redirects'])
    def test_no_visual_placeholder_or_conflict(self):
        for h in ({'visual':{'status':'ok','rows':[]}},{'identity_conflict':True,'visual':{'status':'ok','rows':[('Frente','Possível amolgadela')]}}): self.assertNotIn('Observações visuais',str(cd.blocks({}, {}, '',history=h)))
    def test_map_render_real_png(self):
        h={'visual':{'status':'ok','rows':[('Frente','Possível amolgadela')],'association':'Fotografia associada pelo utilizador'}}; b=cd.blocks({}, {}, '',history=h); self.assertEqual(b[0]['zone_map'],['Frente']); pages=cd.render(PLATE,{'make':'Honda','model':'Accord'}, {},'',history=h); self.assertEqual(len(pages),1); self.assertEqual(Image.open(io.BytesIO(pages[0])).format,'PNG')

class Flow(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_audit.Flow.asyncSetUp
    update=test_audit.Flow.update
    async def test_decoder_results_on_plate_panel(self):
        u=self.update(PLATE); u.message.reply_photo=AsyncMock(); prov={'status':'ok','fields':{'make':'Honda','model':'Accord','vin':VIN}}
        ph={'status':'ok','public_vins':[VIN],'photos':[],'listings':[]}
        h={'vpic':{'status':'ok','specs':{'make':'Honda','model':'Accord','doors':4}}}
        with patch('bot.plate_lookup.enabled',return_value=True),patch('bot.plate_lookup.lookup',return_value=prov),patch('bot.vehicle_photos.enabled',return_value=True),patch('bot.vehicle_photos.collect',return_value=ph),patch('bot.hs.collect',return_value=h),patch('bot.clean_dashboard.model_photo',return_value=None),patch('bot.clean_dashboard.render',return_value=[png()]) as r:
            await bot.handle_text(u,self.ctx); self.assertEqual(r.call_args.args[5]['vpic']['specs']['doors'],4); u.message.reply_photo.assert_awaited_once()
    async def test_session_lock_removes_vision_data(self):
        self.ctx.user_data['user_visual_session']=('x',time.monotonic(),{}); self.ctx.user_data['visual_research_cache']={'x':1}; bot._lock_session(self.ctx); self.assertNotIn('user_visual_session',self.ctx.user_data); self.assertNotIn('visual_research_cache',self.ctx.user_data)

if __name__=='__main__': unittest.main()
