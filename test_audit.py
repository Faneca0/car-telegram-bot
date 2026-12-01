"""Offline audit; uses real SQLite, PDF and OCR, simulated HTTP and Telegram messages.
Run in a disposable copy: python -m unittest discover -v
"""
import asyncio, io, json, os, sys, tempfile, time, types, unittest
from pathlib import Path
from datetime import date
from unittest.mock import patch, Mock, AsyncMock
from types import SimpleNamespace as NS
import importlib.util
import analyzer as a, connectors as c, database as db, local_ai as ai
import automatic_report as ar, message_formatter as mf, vision_ocr as vo

# Import-only substitutes; no Telegram API or framework behavior is tested by these.
if importlib.util.find_spec('telegram') is None:
    for name in ('telegram','telegram.error','telegram.ext'):
        sys.modules[name]=types.ModuleType(name)
    t=sys.modules['telegram']; t.Update=type('Update',(),{})
    t.InlineKeyboardButton=lambda *args,**kwargs: NS(args=args,**kwargs)
    t.InlineKeyboardMarkup=lambda rows: NS(inline_keyboard=rows)
    sys.modules['telegram.error'].BadRequest=type('BadRequest',(Exception,),{})
    ext=sys.modules['telegram.ext']
    for name in ('Application','CommandHandler','MessageHandler','CallbackQueryHandler','filters','ContextTypes'):
        setattr(ext,name,Mock())
import bot

PLATE='AB-12-CD'; VIN='1HGCM82633A004352'

def event(day,km,**kw):
    return dict(date=day,event_date=day,mileage=km,mileage_kind='odometer',unit='km',plate=PLATE,source='fixture',**kw)

class Core(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.p=patch.object(db,'DB_NAME',str(Path(self.tmp.name)/'test.db')); self.p.start(); self.addCleanup(self.p.stop)
        db.init_db()
    def test_db_profile_survives_reopen(self):
        db.upsert_vehicle('PLATE_'+PLATE,{ar.PROFILE:ar.parse_profile(['Renault','Clio','2015','118000'])})
        db.init_db(); db.upsert_vehicle('PLATE_'+PLATE,{})
        self.assertEqual(db.get_vehicle_data('PLATE_'+PLATE)[0][ar.PROFILE]['km'],118000)
    def test_db_dedup(self):
        db.upsert_vehicle('x',{}); self.assertTrue(db.add_event('x','2024-01-01','test',100,'test','test'))
        self.assertFalse(db.add_event('x','2024-01-01','test',100,'test','test'))
        self.assertEqual(len(db.get_vehicle_data('x')[1]),1)
    def test_db_access(self):
        self.assertFalse(db.is_user_allowed(2,1)); db.grant_access(2); self.assertTrue(db.is_user_allowed(2,1)); db.revoke_access(2); self.assertFalse(db.is_user_allowed(2,1))
    def test_db_cache(self):
        db.set_cached_response('x',{'a':1}); self.assertEqual(db.get_cached_response('x'),{'a':1}); self.assertIsNone(db.get_cached_response('x',0))
    def test_rollback(self):
        r=a.analyze_detailed([event('2023-01-01',150000),event('2024-01-01',100000)],expected_plate=PLATE)
        self.assertIn('MILEAGE_ROLLBACK',[x['code'] for x in r['alerts']]); self.assertEqual(r['risk_level'],'MEDIO')
    def test_same_day_conflict(self):
        r=a.analyze_detailed([event('2024-01-01',150000),event('2024-01-01',100000)],expected_plate=PLATE)
        self.assertEqual(r['coverage']['usable_dates'],0); self.assertIn('SAME_DAY_CONFLICT',[x['code'] for x in r['alerts']])
    def test_wrong_plate(self):
        r=a.analyze_detailed([dict(event('2024-01-01',100000),plate='ZZ-99-ZZ')],expected_plate=PLATE)
        self.assertEqual(r['coverage']['usable_dates'],0)
    def test_future_and_unknown(self):
        r=a.analyze_detailed([event('2099-01-01',100000),dict(event('2024-01-01',100000),mileage_kind='unknown')],expected_plate=PLATE)
        self.assertEqual(r['coverage']['usable_dates'],0)
    def test_pdf_real_text(self):
        import fitz
        path=Path(self.tmp.name)/'synthetic.pdf'
        with fitz.open() as doc:
            page=doc.new_page(); page.insert_text((60,60),'Matricula: AB-12-CD\nData de inspeção: 12/05/2024\nQuilometragem: 120000 km\nProxima revisão: 150000 km',fontsize=12); doc.save(path)
        r=a.parse_pdf_detailed(str(path),enable_ocr=False)
        self.assertEqual([(x['date'],x['mileage']) for x in r['events'] if x['mileage_kind']=='odometer'],[('2024-05-12',120000)])
    def test_pdf_corrupt(self):
        path=Path(self.tmp.name)/'bad.pdf'; path.write_bytes(b'not a PDF')
        with self.assertRaises(a.DocumentError): a.parse_pdf_detailed(str(path))
    def test_ocr_real(self):
        from PIL import Image,ImageDraw,ImageFont
        im=Image.new('RGB',(900,220),'white'); ImageDraw.Draw(im).text((40,40),PLATE,font=ImageFont.truetype('DejaVuSans.ttf',100),fill='black')
        buf=io.BytesIO(); im.save(buf,format='PNG'); self.assertEqual(ai.read_identifiers(ai.ocr_image(buf.getvalue())),('PLATE',PLATE))
    def test_ocr_invalid(self):
        with self.assertRaises(a.AnalyzerError): ai.ocr_image(b'invalid')
    def test_ocr_ambiguous(self):
        self.assertEqual(ai.read_identifiers('AB-12-CD ZZ-99-ZZ'),(None,None))
    def test_legacy_vision_normalization(self):
        self.assertEqual(vo._normalize('PLATE','ab12cd'),PLATE)
    def test_html_safe(self):
        out=mf.build_chat_report_messages(PLATE,{'make':'<script> & test'},[],[],[],'INDETERMINADO')
        self.assertNotIn('<script>',''.join(out)); self.assertIn('&lt;script&gt;',''.join(out)); self.assertTrue(all(len(x.encode('utf-16-le'))//2<=3800 for x in out))
    @patch('connectors._get_json')
    def test_vpic(self,get):
        get.return_value={'Results':[{'VIN':VIN,'ErrorCode':'0','Make':'HONDA','Model':'Accord','ModelYear':'2003'}]}
        self.assertEqual(c._decode_vin(VIN)['specs']['make'],'HONDA')
    @patch('connectors._get_json')
    def test_vpic_mismatch(self,get):
        get.return_value={'Results':[{'VIN':'WRONG','ErrorCode':'0','Make':'HONDA'}]}
        with self.assertRaises(c.ConnectorError): c._decode_vin(VIN)
    @patch('connectors._get_json')
    @patch.dict('os.environ', {'CONNECTORS_ALLOW_EXTERNAL': '1'})
    def test_market_pipeline(self,get):
        get.side_effect=[{'makes':['Renault']},{'models':['Clio']},{'found':True,'comps':5,'low':7990,'median':8300,'high':9980,'rough':False}]
        self.assertEqual(c.estimate_market('renault','clio',2015,118000)['median'],8300); self.assertEqual(get.call_count,3)
        self.assertEqual(c.estimate_market('Renault','Clio',2015,118000)['median'],8300); self.assertEqual(get.call_count,3)
    @patch('connectors._get_json')
    @patch.dict('os.environ', {'CONNECTORS_ALLOW_EXTERNAL': '1'})
    def test_market_bad_prices(self,get):
        get.side_effect=[{'makes':['Renault']},{'models':['Clio']},{'found':True,'comps':5,'low':9999,'median':8300,'high':9980}]
        with self.assertRaises(c.ConnectorError): c.estimate_market('Renault','Clio',2015,118000)
    @patch('connectors._get_json')
    def test_pt_no_external(self,get):
        specs,notes=c.run_all_connectors('PLATE',PLATE); self.assertFalse(specs); self.assertIn('Não foi consultada',notes[0]['details']); get.assert_not_called()
    @patch.dict(os.environ,{'CONNECTORS_ALLOW_EXTERNAL':'0'})
    @patch('connectors._get_json')
    def test_disabled_external(self,get):
        c.run_all_connectors('VIN',VIN); get.assert_not_called()
        with self.assertRaises(c.ConnectorError): c.estimate_market('Renault','Clio',2015,118000)
    @patch('automatic_report._recall_summary',return_value='Consulta nova')
    @patch.dict('os.environ', {'CONNECTORS_ALLOW_EXTERNAL': '1'})
    def test_old_recall_not_reused_for_new_profile(self,recall):
        profile=ar.parse_profile(['Renault','Clio','2015','118000'])
        with patch('automatic_report.estimate_market',return_value={'found':False,'comps':0}):
            text,_=ar.build_auto_report(PLATE,'PLATE',{ar.PROFILE:profile},a.analyze_detailed([]),[{'source':'NHTSA — recolhas por modelo','details':'Consulta antiga BMW'}])
        self.assertNotIn('Consulta antiga BMW',text)
        recall.assert_called_once()
    def test_profile_price_upper_bound(self):
        self.assertEqual(ar.parse_profile(['Renault','Clio','2015','118000','10000000'])['price'],10000000)
    def test_unknown_null(self):
        self.assertFalse(ar.known('null'))
    def test_session_timeout(self):
        ctx=NS(user_data={'auth_last_activity':10,'active_vehicle':('a','b','c')}); self.assertFalse(bot._session_active(ctx,1810)); self.assertNotIn('active_vehicle',ctx.user_data)
    def test_split_unicode(self):
        self.assertTrue(all(len(x.encode('utf-16-le'))//2<=3800 for x in bot._split('🚗'*5000)))
    def test_scoped_storage(self):
        with patch.object(bot,'OWNER_ID',1):
            self.assertNotEqual(bot._record_key(1,'PLATE',PLATE),bot._record_key(2,'PLATE',PLATE))
    def test_store_candidates(self):
        db.upsert_vehicle('x',{}); self.assertEqual(bot._store_candidates('x',[event('2024-01-01',100000)],'PLATE',PLATE,'fixture'),(1,0)); self.assertEqual(bot._store_candidates('x',[event('2024-01-01',100000)],'PLATE',PLATE,'fixture'),(0,1)); self.assertFalse(bot._read_events(db.get_vehicle_data('x')[1])[0]['verified'])

class Flow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        for p in (patch.object(db,'DB_NAME',str(Path(self.tmp.name)/'test.db')),patch.object(bot,'OWNER_ID',1),patch.dict(os.environ,{'LOCAL_AI_ENABLED':'0','CONNECTORS_ALLOW_EXTERNAL':'1'}),patch('bot.clean_dashboard.model_photo',return_value=None)):
            p.start(); self.addCleanup(p.stop)
        db.init_db(); self.ctx=NS(user_data={'auth_last_activity':time.monotonic()},args=[])
    def update(self,text,uid=1):
        msg=NS(text=text,reply_text=AsyncMock(),reply_photo=AsyncMock(), reply_document=AsyncMock(),delete=AsyncMock()); return NS(message=msg,effective_message=msg,effective_user=NS(id=uid),effective_chat=NS(type='private'),callback_query=None)
    def replies(self,u): return '\n'.join(x.args[0] for x in u.message.reply_text.await_args_list)
    async def test_plate_sends_the_panel_before_the_automatic_pdf(self):
        update = self.update(PLATE)
        order = []
        update.message.reply_photo.side_effect = lambda **_: order.append('panel')
        update.message.reply_document.side_effect = lambda **_: order.append('pdf')
        await bot.handle_text(update, self.ctx)
        self.assertEqual(order, ['panel', 'pdf'])
        self.assertTrue(update.message.reply_document.await_args.kwargs['document'].getvalue().startswith(b'%PDF'))

    async def test_plate_profile_repeat(self):
        u=self.update(PLATE); await bot.handle_text(u,self.ctx); u.message.reply_photo.assert_awaited_once(); u.message.reply_text.assert_not_awaited()
        with patch('automatic_report.estimate_market',return_value={'found':True,'low':7990,'median':8300,'high':9980,'comps':5,'rough':True}) as market, patch('automatic_report._recall_summary',return_value='Campanhas teste'):
            u=self.update('Renault | Clio | 2015 | 118000 | 8900'); await bot.handle_text(u,self.ctx); u.message.reply_photo.assert_awaited_once(); market.assert_called_once()
            self.ctx=NS(user_data={'auth_last_activity':time.monotonic()},args=[]); u=self.update(PLATE); await bot.handle_text(u,self.ctx); u.message.reply_photo.assert_awaited_once(); self.assertEqual(market.call_count,2)
    async def test_guest_denied(self):
        u=self.update(PLATE,2); await bot.handle_text(u,self.ctx); u.message.reply_text.assert_not_awaited()
    async def test_locked(self):
        self.ctx.user_data={}; u=self.update(PLATE); await bot.handle_text(u,self.ctx); self.assertIn('Sessão bloqueada',self.replies(u))
    async def test_ai_failure_report_still_delivered(self):
        with patch.dict(os.environ,{'LOCAL_AI_ENABLED':'1'}),patch('automatic_report.estimate_market',return_value={'found':False,'comps':0}),patch('automatic_report._recall_summary',return_value='teste'),patch('bot.generate_local_vehicle_brief',side_effect=a.AnalyzerError('timeout')) as ai:
            u=self.update(PLATE+' | Renault | Clio | 2015 | 118000'); await bot.handle_text(u,self.ctx); u.message.reply_photo.assert_awaited_once(); ai.assert_not_called(); self.assertNotIn('IA local:',self.replies(u))
    async def test_login_password_not_forwarded(self):
        self.ctx.user_data={'auth_wait_until':time.monotonic()+120}; u=self.update('synthetic-password')
        with patch.object(bot,'BOT_PASSWORD','synthetic-password'),patch('bot.run_all_connectors') as connector:
            await bot.handle_text(u,self.ctx); self.assertIn('Sessão desbloqueada',self.replies(u)); u.message.delete.assert_awaited_once(); connector.assert_not_called()
    async def test_vin_connector_failure_report(self):
        with patch('bot.run_all_connectors',side_effect=c.ConnectorError('offline')):
            u=self.update(VIN); await bot.handle_text(u,self.ctx); u.message.reply_photo.assert_awaited_once(); u.message.reply_text.assert_not_awaited()

if __name__=='__main__': unittest.main()
