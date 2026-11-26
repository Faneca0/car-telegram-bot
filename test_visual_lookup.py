"""Offline tests for owner-only free lookup and visual Telegram reports."""
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock, Mock
from PIL import Image
import database as db
import plate_lookup as pl
from analyzer import analyze_detailed
from automatic_report import build_auto_report, PROFILE
from visual_report import render_dashboard, format_sections
import test_audit  # its offline Telegram import shim is used only if PTB is absent
import bot

PLATE='AB-12-CD'
FIXTURE={'plate':'AB12CD','country':'PT','make':'Renault','model':'Clio','year':2015,'version':'1.5 dCi','fuelType':'Diesel','engineSize':'1461','horsePower':90,'vin':'1HGCM82633A004352','mileage':118000,'priceEstimate':{'currency':'EUR','market':'PT','low':{'price':7990},'median':8300,'high':{'price':9980},'sampleSize':5}}

class Lookup(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        for p in (patch.object(db,'DB_NAME',str(Path(self.tmp.name)/'test.db')),patch.dict(os.environ,{'MYCARPLATE_PERSONAL_USE':'1','CONNECTORS_ALLOW_EXTERNAL':'1'})):
            p.start(); self.addCleanup(p.stop)
        db.init_db()
    def test_normalize(self):
        x=pl.normalize(FIXTURE,'AB12CD'); self.assertEqual(x['fields']['make'],'Renault'); self.assertEqual(x['market']['median'],8300); self.assertEqual(x['fields']['reported_km'],118000)
    def test_wrong_plate(self):
        with self.assertRaises(ValueError): pl.normalize(FIXTURE,'ZZ99ZZ')
    def test_inferred_omitted(self):
        x=pl.normalize(dict(FIXTURE,inferredFields=['engineSize']),'AB12CD'); self.assertNotIn('engine_size',x['fields'])
    def test_bad_market(self):
        x=pl.normalize(dict(FIXTURE,priceEstimate=dict(FIXTURE['priceEstimate'],median=200000)),'AB12CD'); self.assertIsNone(x['market'])
    def test_no_paid_path(self):
        with patch.dict(os.environ,{'MYCARPLATE_PERSONAL_USE':'0'}),patch('plate_lookup.requests.Session') as session:
            self.assertEqual(pl.lookup(PLATE)['status'],'disabled'); session.assert_not_called()
    def test_request_and_rate_limit(self):
        import json
        with patch('plate_lookup.requests.Session') as session:
            get=session.return_value.__enter__.return_value.get
            r=get.return_value.__enter__.return_value; r.status_code=200; r.iter_content.return_value=[json.dumps({'success':True,'data':FIXTURE}).encode()]
            self.assertEqual(pl.lookup(PLATE)['status'],'ok'); self.assertEqual(pl.lookup(PLATE)['status'],'limit'); self.assertEqual(get.call_count,1)
            self.assertNotIn('X-API-Key',get.call_args.kwargs['headers']); self.assertEqual(get.call_args.kwargs['params']['marketPrice'],'true')
    def test_429(self):
        with patch('plate_lookup.requests.Session') as session:
            r=session.return_value.__enter__.return_value.get.return_value.__enter__.return_value; r.status_code=429; r.headers={'Retry-After':'3600'}
            self.assertEqual(pl.lookup(PLATE)['status'],'limit'); self.assertFalse(pl._reserve(time.time()+120))
    def test_quota_day(self):
        from datetime import datetime, timezone
        t=datetime(2025,1,1,tzinfo=timezone.utc).timestamp()
        for i in range(25): self.assertTrue(pl._reserve(t+i*66))
        self.assertFalse(pl._reserve(t+26*66)); self.assertTrue(pl._reserve(t+86400))
    def test_report_no_km_needed(self):
        with patch('automatic_report.estimate_market') as m,patch('automatic_report._recall_summary') as r:
            report,fields=build_auto_report(PLATE,'PLATE',{},analyze_detailed([]),[],pl.normalize(FIXTURE,'AB12CD'))
            self.assertIn('8 300 €',report); self.assertIn('sem data documentada',report); self.assertIn('MyCarPlate',report); m.assert_not_called(); r.assert_not_called()
    def test_conflict_stops_price(self):
        report,_=build_auto_report(PLATE,'PLATE',{'make':'Ford'},analyze_detailed([]),[],pl.normalize(FIXTURE,'AB12CD'))
        self.assertIn('Divergência',report); self.assertNotIn('8 300 €',report)
    def test_html(self):
        out='\n'.join(format_sections('DOSSIÊ AUTOMÓVEL\n1. Identificação\n<script>&'))
        self.assertIn('&lt;script&gt;&amp;',out); self.assertNotIn('<script>',out)
    def test_png(self):
        a=analyze_detailed([]); report,fields=build_auto_report(PLATE,'PLATE',{},a,[],pl.normalize(FIXTURE,'AB12CD'))
        with Image.open(io.BytesIO(render_dashboard(PLATE,fields,a,report))) as im: self.assertEqual(im.size,(1080,1560)); self.assertEqual(im.format,'PNG')

class Flow(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_audit.Flow.asyncSetUp
    update = test_audit.Flow.update
    replies = test_audit.Flow.replies
    async def test_owner_visual_and_private_data(self):
        provider=pl.normalize(FIXTURE,'AB12CD'); u=self.update(PLATE); u.message.reply_photo=AsyncMock()
        with patch.dict(os.environ,{'MYCARPLATE_PERSONAL_USE':'1'}),patch('bot.plate_lookup.lookup',return_value=provider) as lookup:
            await bot.handle_text(u,self.ctx)
            lookup.assert_called_once_with(PLATE); u.message.reply_photo.assert_awaited_once(); self.assertIn('8 300 €',self.replies(u)); self.assertIn('MyCarPlate',self.replies(u))
            vehicle,events=db.get_vehicle_data('PLATE_'+PLATE); self.assertNotIn('Renault',str(vehicle)); self.assertNotIn(FIXTURE['vin'],str(events))
            await bot.lock_cmd(u,self.ctx); self.assertNotIn('plate_lookup_session',self.ctx.user_data)
    async def test_authorized_guest_no_provider(self):
        db.grant_access(2); u=self.update(PLATE,2)
        with patch.dict(os.environ,{'MYCARPLATE_PERSONAL_USE':'1'}),patch('bot.plate_lookup.lookup') as lookup:
            await bot.handle_text(u,self.ctx); lookup.assert_not_called()
    async def test_photo_failure_falls_back(self):
        u=self.update(PLATE); u.message.reply_photo=AsyncMock(side_effect=RuntimeError('upload failed'))
        await bot.handle_text(u,self.ctx); self.assertIn('DOSSIÊ AUTOMÓVEL',self.replies(u))

if __name__=='__main__': unittest.main()