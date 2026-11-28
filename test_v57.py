"""Offline regressions: plate-first discovery, identity gates, real-value extraction."""
import time
from datetime import date,timedelta
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import test_audit
import bot
import investigation_pt as ip
import vin_international as vi
import clean_dashboard as cd
import vehicle_photos as vp

PLATE='AB-12-CD'; VIN='1HGCM82633A004352'; OTHER='1HGCM82633A004353'
URL='https://www.standvirtual.com/carros/anuncio/honda-accord-ID123.html'

def payload(text,url=URL):
    return {'results':[{'url':url,'content':text}]}

def provider(vin=VIN):
    return {'status':'ok','fields':{'make':'Honda','model':'Accord','vin':vin}}

def photos(*vins):
    return {'status':'ok','public_vins':list(vins),'photos':[],'listings':[]}

class Identity(unittest.TestCase):
    def test_explicit_pair(self):
        self.assertEqual(ip.public_vins([payload(f'Matrícula: {PLATE}; VIN: {VIN}')],PLATE),[VIN])
    def test_reject_wrong_plate_and_separate_blocks(self):
        for text in [f'Matrícula: ZZ-99-ZZ; VIN: {VIN}',f'Matrícula: {PLATE}...VIN: {VIN}',f'{PLATE}; VIN: {VIN}',f'Matrícula: {PLATE}; VIN: {VIN}; ZZ-99-ZZ',f'Matrícula: {PLATE}; VIN: {VIN}; exemplo',f'Matrícula: {PLATE}; VIN: {VIN}; {OTHER}']:
            with self.subTest(text=text): self.assertEqual(ip.public_vins([payload(text)],PLATE),[])
    def test_untrusted_or_category_url(self):
        for url in ('https://standvirtual.com.evil.org/carros/anuncio/x','https://standvirtual.com/carros'):
            self.assertEqual(ip.public_vins([payload(f'Matrícula: {PLATE}; VIN: {VIN}',url)],PLATE),[])
    def test_confirmed_independent_value(self):
        self.assertEqual(ip.resolve_public_vin(photos(VIN),provider()),(VIN,False))
    def test_provider_only_never_promoted(self):
        self.assertEqual(ip.resolve_public_vin(photos(),provider()),(None,False))
    def test_public_only_not_promoted(self):
        self.assertEqual(ip.resolve_public_vin(photos(VIN),{'status':'limit'}),(None,False))
    def test_conflicts_block(self):
        self.assertEqual(ip.resolve_public_vin(photos(OTHER),provider()),(None,True))
        self.assertEqual(ip.resolve_public_vin(photos(VIN,OTHER),provider()),(None,True))
    def test_collect_retains_public_vin(self):
        with patch.object(vp,'search',return_value=('ok',payload(f'Matrícula: {PLATE}; VIN: {VIN}'))):
            self.assertEqual(vp.collect(PLATE)['public_vins'],[VIN])

class International(unittest.TestCase):
    def test_dated_damage_lot(self):
        r=vi.extract(payload(f'VIN: {VIN}\nLot: 12345678\nOdometer: 125,000 km\nAuction date: 2024-02-01\nPrimary damage: Front end','https://www.copart.com/lot/12345678'),VIN)[0]
        self.assertEqual((r['km'],r['date'],r['damage']),(125000,'2024-02-01','Frontal'))
        b=cd.blocks({}, {}, '', history={'vin_web':{'status':'ok','records':[r]}})[0]
        self.assertIn('01/02/2024',b['rows'][0][0]); self.assertIn('Dano declarado: Frontal',b['rows'][0][1])
    def test_eur_and_km(self):
        r=vi.extract(payload(f'VIN: {VIN}\nPreço: 12.500 EUR\nQuilometragem: 120.000 km\nPublication date: 2024-01-01'),VIN)[0]
        self.assertEqual((r['price_eur'],r['km'],r['date']),(12500,120000,'2024-01-01'))
    def test_unrelated_auction_page_rejected(self):
        self.assertEqual(vi.extract(payload(f'VIN: {VIN}\nLot: 12345678','https://copart.com/about'),VIN),[])
    def test_ambiguous_fields_omitted(self):
        r=vi.extract(payload(f'VIN: {VIN}\nLot: 12345678\nOdometer: 10000 km\nMileage: 20000 km\nPrimary damage: Front end or side\nAuction date: 01/02/2024','https://copart.com/lot/12345678'),VIN)[0]
        self.assertFalse({'km','damage','date'} & set(r))
    def test_financing_price_not_used(self):
        self.assertEqual(vi.extract(payload(f'VIN: {VIN}\nPrice: 10000 EUR\nMonthly finance'),VIN),[])
    def test_no_empty_panel(self):
        self.assertEqual(cd.blocks({}, {}, '', history={'vin_web':{'status':'ok','records':[]}}),[])
    def test_identity_warning_visible(self):
        b=cd.blocks({}, {}, '', history={'identity_conflict':True})
        self.assertIn('pesquisa internacional suspensa',str(b))

class Flow(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_audit.Flow.asyncSetUp
    update=test_audit.Flow.update
    async def test_plate_first_then_international(self):
        u=self.update(PLATE); u.message.reply_photo=AsyncMock(); order=[]
        def public(p): order.append('plate'); return photos(VIN)
        def history(v,*args,**kw): order.append(('history',v)); return {}
        with patch('bot.plate_lookup.enabled',return_value=True),patch('bot.plate_lookup.lookup',return_value=provider()),patch('bot.vehicle_photos.enabled',return_value=True),patch('bot.vehicle_photos.collect',side_effect=public),patch('bot.hs.collect',side_effect=history),patch('bot.clean_dashboard.model_photo',return_value=None):
            await bot.handle_text(u,self.ctx)
        self.assertEqual(order,['plate',('history',VIN)])
        u.message.reply_photo.assert_awaited_once()
    async def test_conflict_no_vin_forwarded(self):
        u=self.update(PLATE); u.message.reply_photo=AsyncMock()
        with patch('bot.plate_lookup.enabled',return_value=True),patch('bot.plate_lookup.lookup',return_value=provider()),patch('bot.vehicle_photos.enabled',return_value=True),patch('bot.vehicle_photos.collect',return_value=photos(OTHER)),patch('bot.hs.collect',return_value={}) as q,patch('bot.clean_dashboard.model_photo',return_value=None):
            await bot.handle_text(u,self.ctx)
        self.assertIsNone(q.call_args.args[0]); self.assertTrue(q.call_args.kwargs['conflict'])
    async def test_photo_cache_switch_and_clear(self):
        c=SimpleNamespace(user_data={'auth_last_activity':time.monotonic()})
        with patch('bot.vehicle_photos.collect',side_effect=[photos(VIN),photos(OTHER)]) as q:
            a=bot._select(c,bot.OWNER_ID,'PLATE',PLATE); await bot._research_plate(c,a)
            b=bot._select(c,bot.OWNER_ID,'PLATE','ZZ-99-ZZ'); await bot._research_plate(c,b)
            bot._select(c,bot.OWNER_ID,'PLATE',PLATE); self.assertEqual(await bot._research_plate(c,a),photos(VIN))
            self.assertEqual(q.call_count,2)
        bot._lock_session(c); self.assertNotIn('plate_research_cache',c.user_data); self.assertNotIn('vin_research_cache',c.user_data)
    async def test_photo_failure_not_cached(self):
        c=SimpleNamespace(user_data={'auth_last_activity':time.monotonic()})
        a=bot._select(c,bot.OWNER_ID,'PLATE',PLATE)
        with patch('bot.vehicle_photos.collect',side_effect=[{'status':'unavailable'},photos(VIN)]) as q:
            await bot._research_plate(c,a); self.assertEqual(await bot._research_plate(c,a),photos(VIN)); self.assertEqual(q.call_count,2)

class PurchaseComparison(unittest.TestCase):
    def test_recent_price_delta(self):
        d=date.today().isoformat(); pr={'status':'ok','market':{'as_of':d}}
        report='7 000 € – 11 000 € | Mediana: 9 000 € | Comparáveis: 20\nMyCarPlate — estimativa'
        ph={'status':'ok','listings':[{'date':d,'price':9900}]}
        rows=dict(cd.blocks({}, {},report,provider=pr,photos=ph)[0]['rows'])
        self.assertIn('+900 € (+10,0%)',rows['Face à mediana'])
        for newph,hist in [({'status':'ok','listings':[{'date':d,'price':9900},{'date':d,'price':9500}]},{}),(ph,{'identity_conflict':True}),({'status':'ok','listings':[{'date':(date.today()-timedelta(days=60)).isoformat(),'price':9900}]},{})]:
            rows=dict(cd.blocks({}, {},report,provider=pr,photos=newph,history=hist)[0]['rows'])
            self.assertNotIn('Face à mediana',rows)
    def test_independent_disagrees_when_provider_unavailable(self):
        self.assertEqual(ip.resolve_public_vin(photos(OTHER),{'status':'limit'},VIN),(None,True))
