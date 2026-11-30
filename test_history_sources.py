import json, os, tempfile, time, unittest, io
from pathlib import Path
from unittest.mock import patch, AsyncMock
from PIL import Image
import test_audit
import database as db
import history_sources as hs
import bot
import investigation as inv
from analyzer import analyze_detailed
from automatic_report import build_auto_report
from visual_report import render_dashboard
from test_visual_lookup import FIXTURE
import plate_lookup
VIN='1HGCM82633A004352'; PLATE='AB-12-CD'
OTHER='1HGCM82633A004353'
AUCTION={'ok':True,'data':{'vin':VIN,'platform':'copart','lot_number':'12345678','auction':{'last_sold_day':'2024-08-01','last_sold_status':'Sold'},'pricing':{'last_sold_price_usd':4200},'condition':{'primary_damage':'Front end','loss':'Collision'},'sale_document':{'name':'SALVAGE TITLE'},'odometer':{'km':125000},'media':{'thumbs_count':8},'history':[{'date':'2024-07-01','platform':'copart','price':3000,'status':'Not sold'}],'vin_lots':[{'vin':OTHER,'lot_number':'bad','condition':{'primary_damage':'Flood'}}]}}
MOT={'registration':'AB12CDE','vin':VIN,'make':'Honda','model':'Accord','motTests':[{'completedDate':'2023-06-01 10:00:00','motTestNumber':'123','testResult':'PASSED','odometerValue':'10000','odometerUnit':'MI','odometerResultType':'READ','defects':[]},{'completedDate':'2024-06-01','motTestNumber':'456','testResult':'FAILED','odometerValue':'10000','odometerUnit':'KM','odometerResultType':'READ','defects':[{'text':'Brake defect','type':'DANGEROUS','dangerous':True}]},{'completedDate':'2025-01-01','motTestNumber':'789','testResult':'PASSED','odometerValue':'30','odometerUnit':'KM','odometerResultType':'NO_READ'}]}

class Sources(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        for p in (patch.object(db,'DB_NAME',str(Path(self.tmp.name)/'test.db')),patch.dict(os.environ,{'CONNECTORS_ALLOW_EXTERNAL':'1','APIBARA_FREE_ONLY':'0','DVSA_ENABLED':'0','CARBOT_RECALL_CATALOGUE':str(Path(self.tmp.name)/'recalls.json')})):
            p.start(); self.addCleanup(p.stop)
        db.init_db()
    def test_auction_payload(self):
        a=hs.auction_normalize(AUCTION,VIN); self.assertEqual(len(a['lots']),1); self.assertEqual(a['lots'][0]['damage'],'Front end'); self.assertEqual(a['lots'][0]['photos'],8)
        report='\n'.join(hs.history_lines({'auction':a})); self.assertIn('SALVAGE TITLE',report); self.assertIn('não equivalem',report); self.assertNotIn('Flood',report)
    def test_auction_wrong_vin(self):
        with self.assertRaises(hs.SourceError): hs.auction_normalize(AUCTION,OTHER)
    def test_auction_never_paid_without_opt_in(self):
        with patch.dict(os.environ,{'APIBARA_API_KEY':'fake'}),patch.object(hs,'request_json') as req:
            self.assertEqual(hs.auction_lookup(VIN)['status'],'not_configured'); req.assert_not_called()
    def test_auction_free_quota(self):
        t=1704067200
        for i in range(90): self.assertTrue(hs.reserve_auction(t+i*3))
        self.assertFalse(hs.reserve_auction(t+300)); self.assertTrue(hs.reserve_auction(t+40*86400))
    def test_auction_429(self):
        with patch.dict(os.environ,{'APIBARA_API_KEY':'fake','APIBARA_FREE_ONLY':'1'}),patch.object(hs,'request_json',side_effect=hs.SourceError('limit')) as req:
            self.assertEqual(hs.auction_lookup(VIN)['status'],'limit'); self.assertEqual(req.call_count,1)
    def test_mot_units_and_defects(self):
        m=hs.mot_normalize(MOT,VIN); self.assertEqual(m['tests'][0]['km'],16093); self.assertIsNone(m['tests'][2]['km']); self.assertIn('PERIGOSO','\n'.join(hs.history_lines({'mot':m})))
        ev=hs.mot_events({'mot':m},VIN); self.assertEqual(len(ev),2); self.assertTrue(ev[0]['verified']); self.assertFalse(hs.mot_events({'mot':m},VIN,'PLATE')[0]['verified'])
        a=analyze_detailed(ev,expected_vin=VIN); self.assertIn('MILEAGE_ROLLBACK',[x['code'] for x in a['alerts']])
    def test_mot_wrong_vin(self):
        with self.assertRaises(hs.SourceError): hs.mot_normalize(MOT,OTHER)
    def test_mot_no_echo(self):
        data=dict(MOT); data.pop('vin'); m=hs.mot_normalize(data,VIN); self.assertFalse(hs.mot_events({'mot':m},VIN)[0]['verified'])
    def test_mot_token_url_is_fixed(self):
        with patch.dict(os.environ,{'DVSA_CLIENT_ID':'fake','DVSA_CLIENT_SECRET':'secret','DVSA_TOKEN_URL':'https://evil.example/oauth2/v2.0/token'}),patch.object(hs,'request_json') as req:
            with self.assertRaises(hs.SourceError): hs.mot_token()
            req.assert_not_called()
    def test_provider_vin_not_forwarded(self):
        self.assertEqual(hs.independent_vin('PLATE',PLATE,{},[],{'fields':{'vin':VIN}}),(None,False))
        self.assertEqual(hs.independent_vin('PLATE',PLATE,{'independent_vin_v5':OTHER},[],{'fields':{'vin':VIN}}),(None,True))
    def test_vin_linked_only_if_plate_matches(self):
        self.assertEqual(hs.independent_vin('PLATE',PLATE,{},[{'vin':VIN,'plate':PLATE}]),(VIN,False))
        self.assertEqual(hs.independent_vin('PLATE',PLATE,{},[{'vin':VIN,'plate':'ZZ-99-ZZ'}]),(None,False))
    def test_guests_do_not_call_keyed_sources(self):
        with patch.object(hs,'auction_lookup') as a,patch.object(hs,'mot_lookup') as m:
            hs.collect(VIN,'Audi','A1',owner=False); a.assert_not_called(); m.assert_not_called()
    def test_refresh_catalogue_no_identifiers_and_local_matching(self):
        rows=[{'numero_fiche':'A','marque_produit':'Audi','modeles_ou_references':'A1, A3','motif_rappel':'airbag','date_publication':'2024-01-01'},{'numero_fiche':'B','marque_produit':'Audi','modeles_ou_references':'A10','motif_rappel':'wrong'}]
        with patch.object(hs,'request_json',return_value={'total_count':2,'results':rows}) as req:
            self.assertEqual(hs.refresh_catalogue(),2)
            self.assertNotIn('Audi',str(req.call_args)); self.assertNotIn(VIN,str(req.call_args))
        r=hs.recall_candidates('Audi','A1'); self.assertEqual(r['total'],1); self.assertEqual(r['records'][0]['id'],'A')
    def test_document_identity_and_no_false_accident(self):
        text=f'Matrícula: {PLATE}\nVIN: {VIN}\nSem sinistros em 12/01/2024\nPerda total'
        v=hs.document_candidates(text,'PLATE',PLATE); self.assertEqual(v['vin'],VIN); self.assertEqual(len(v['mentions']),2)
        self.assertFalse(hs.document_candidates(text,'PLATE','ZZ-99-ZZ')['mentions'])
        self.assertIsNone(hs.document_candidates(text+'\nVIN: '+OTHER,'PLATE',PLATE)['vin'])
        self.assertIn('negações','\n'.join(hs.document_lines([{'type':'Menção documental: Sinistro','source':'test.pdf'}])))
    def test_document_dua_fields(self):
        self.assertEqual(hs.document_candidates(f'A. {PLATE}\nE. {VIN}','PLATE',PLATE)['vin'],VIN)
    def test_report_no_manual_links(self):
        r,_=build_auto_report(PLATE,'PLATE',{},analyze_detailed([]),[],history={'auction':hs.auction_normalize(AUCTION,VIN),'mot':hs.mot_normalize(MOT,VIN)})
        self.assertNotIn('https://',r); self.assertNotIn('Google',r); self.assertIn('Front end',r); self.assertIn('Brake defect',r)
    def test_rdw_insurance(self):
        with patch.object(inv,'_rdw_request',return_value={'kenteken':'AB12CD','merk':'Audi','wam_verzekerd':'Ja'}):
            r=inv.rdw_lookup('AB12CD'); self.assertIn('Seguro obrigatório registado',inv.rdw_report(r))
    def test_rdw_defects_and_recall_status(self):
        def response(method,url,**kw):
            self.assertEqual(kw['params']['kenteken'],'AB12CD')
            if url==hs.RDW_DEFECTS: return [{'kenteken':'AB12CD','gebrek_identificatie':'A123','meld_datum_door_keuringsinstantie_dt':'2024-05-01T00:00:00'}]
            return [{'kenteken':'AB12CD','referentiecode_rdw':'R123','code_status':'O'}]
        with patch.object(hs,'request_json',side_effect=response):
            r=hs.rdw_additional('AB12CD'); text=hs.rdw_additional_lines(r)
            self.assertIn('A123',text); self.assertIn('Recolha pendente',text)
    def test_rdw_wrong_identity(self):
        with patch.object(hs,'request_json',return_value=[{'kenteken':'ZZ99ZZ'}]):
            r=hs.rdw_additional('AB12CD'); self.assertEqual(r['defects']['status'],'identity_conflict')
    def test_dashboard_render(self):
        a=analyze_detailed([]); h={'auction':hs.auction_normalize(AUCTION,VIN),'mot':hs.mot_normalize(MOT,VIN)}
        img=render_dashboard(PLATE,{'make':'Audi','model':'A1'},a,'',history=h,demo=True)
        with Image.open(io.BytesIO(img)) as im: self.assertEqual(im.size,(1080,1560))

class Flow(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_audit.Flow.asyncSetUp
    update=test_audit.Flow.update
    replies=test_audit.Flow.replies
    async def test_auto_plate_no_links_and_no_remote_vin(self):
        u=self.update(PLATE); u.message.reply_photo=AsyncMock()
        with patch.dict(os.environ,{'MYCARPLATE_PERSONAL_USE':'1'}),patch('bot.plate_lookup.lookup',return_value=plate_lookup.normalize(FIXTURE,'AB12CD')),patch('bot.hs.collect',return_value={}) as collect:
            await bot.handle_text(u,self.ctx)
        self.assertIsNone(collect.call_args.args[0]); self.assertNotIn('https://',self.replies(u)); u.message.reply_photo.assert_awaited_once()
    async def test_auto_linked_vin_and_no_extra_on_menu(self):
        u=self.update(PLATE+' | '+VIN); u.message.reply_photo=AsyncMock()
        with patch('bot.hs.collect',return_value={'auction':hs.auction_normalize(AUCTION,VIN),'mot':hs.mot_normalize(MOT,VIN)}) as collect:
            await bot.handle_text(u,self.ctx)
            self.assertEqual(collect.call_args.args[0],VIN)
            self.assertIn('Front end', str(self.ctx.user_data['history_session'][2]))
            u.message.reply_photo.assert_awaited()
            pages = u.message.reply_photo.await_args_list
            if len(pages) > 1:
                for index, page in enumerate(pages, 1):
                    self.assertTrue(page.kwargs['caption'].endswith(f'{index}/{len(pages)}'))
            u2=self.update(PLATE); u2.message.reply_photo=AsyncMock(); await bot.handle_text(u2,self.ctx); self.assertEqual(collect.call_count,1)
        bot._lock_session(self.ctx); self.assertNotIn('history_session',self.ctx.user_data)

if __name__=='__main__': unittest.main()
