import io
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
from PIL import ImageDraw
import test_audit
import bot
import plate_lookup as pl
import clean_dashboard as cd
import database

class SessionCache(unittest.IsolatedAsyncioTestCase):
    async def test_switch_plate_keeps_recent_result(self):
        c=SimpleNamespace(user_data={'auth_last_activity':time.monotonic()})
        a={'status':'ok','fields':{'make':'Audi','model':'A1'}}
        b={'status':'ok','fields':{'make':'Citroen','model':'Berlingo'}}
        with patch.object(pl,'lookup',side_effect=[a,b]) as lookup:
            bot._select(c,bot.OWNER_ID,'PLATE','AL-31-EP')
            self.assertEqual(await bot._plate_provider(c,'AL-31-EP'),a)
            bot._select(c,bot.OWNER_ID,'PLATE','AL-31-EL')
            self.assertEqual(await bot._plate_provider(c,'AL-31-EL'),b)
            bot._select(c,bot.OWNER_ID,'PLATE','AL-31-EP')
            self.assertEqual(await bot._plate_provider(c,'AL-31-EP'),a)
            self.assertEqual(lookup.call_count,2)
        bot._lock_session(c)
        self.assertNotIn('plate_lookup_session',c.user_data)
    async def test_limit_is_not_cached(self):
        c=SimpleNamespace(user_data={'auth_last_activity':time.monotonic()})
        with patch.object(pl,'lookup',side_effect=[{'status':'limit'},{'status':'ok'}]) as lookup:
            self.assertEqual((await bot._plate_provider(c,'AL-31-EP'))['status'],'limit')
            self.assertEqual((await bot._plate_provider(c,'AL-31-EP'))['status'],'ok')
            self.assertEqual(lookup.call_count,2)
    async def test_expired_result_not_reused(self):
        c=SimpleNamespace(user_data={'auth_last_activity':time.monotonic(),'plate_lookup_session':{'AL-31-EP':(time.monotonic()-601,{'status':'ok','old':True})}})
        with patch.object(pl,'lookup',return_value={'status':'unavailable'}) as lookup:
            self.assertEqual((await bot._plate_provider(c,'AL-31-EP'))['status'],'unavailable'); lookup.assert_called_once()

class Quota(unittest.TestCase):
    def test_read_only_cooldown(self):
        with tempfile.TemporaryDirectory() as td, patch.object(database,'DB_NAME',str(Path(td)/'db')):
            now=time.time(); self.assertTrue(pl._reserve(now)); self.assertFalse(pl._reserve(now+3))
            self.assertEqual(pl.quota_status(now+3),{'status':'limit','limit_reason':'cooldown','retry_after':62})
            self.assertTrue(pl._reserve(now+66))
    def test_blank_panel_explains_limit(self):
        drawn=[]; original=ImageDraw.ImageDraw.text
        def spy(self,xy,text,*args,**kwargs):
            drawn.append(str(text)); return original(self,xy,text,*args,**kwargs)
        with patch.object(ImageDraw.ImageDraw,'text',spy):
            cd.render('AL-31-EP',{}, {},'',{'status':'limit','limit_reason':'cooldown','retry_after':42})
        self.assertIn('Repete em 42 s.',' '.join(drawn)); self.assertNotIn('Consulta sem resultado',' '.join(drawn))
    def test_empty_status_distinctions(self):
        self.assertIn('diário',cd.empty_message({'status':'limit','limit_reason':'daily'}))
        self.assertIn('mensal',cd.empty_message({'status':'limit','limit_reason':'monthly'}))
        self.assertIn('indisponível',cd.empty_message({'status':'unavailable'}))
        self.assertIn('correspondência',cd.empty_message({'status':'not_found'}))

class RecallCompact(unittest.TestCase):
    def test_many_french_records_compact(self):
        history={'recalls':{'status':'ok','total':26,'records':[{'reason':'usure de la chaîne de distribution','id':str(i)} for i in range(12)]+[{'reason':'fuite de carburant','id':str(i)} for i in range(12,20)]}}
        b=cd.blocks({'make':'Citroen','model':'Berlingo'}, {},'', history=history)[0]
        self.assertEqual(dict(b['rows'])['Distribuição / motor'],'12 campanhas')
        self.assertEqual(dict(b['rows'])['Combustível'],'8 campanhas')
        self.assertIn('20 de 26',b['note']); self.assertIn('VIN não confirmada',b['note']); self.assertNotIn('carburant',str(b)); self.assertLessEqual(len(b['rows']),7)
        self.assertEqual(len(cd.render('AL-31-EL',{'make':'Citroen','model':'Berlingo'}, {},'',history=history)),1)
    def test_no_records_no_topic(self):
        self.assertEqual(cd.blocks({}, {},'',history={'recalls':{'status':'ok','records':[]}}),[])
