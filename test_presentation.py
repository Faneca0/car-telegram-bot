"""Offline regression tests for dashboard-first Telegram presentation."""
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import test_audit
from test_visual_lookup import FIXTURE, PLATE
import bot, plate_lookup as pl
from visual_report import format_sections, section_map, summary_text


class Formatting(unittest.TestCase):
    def test_very_long_html_line(self):
        parts=format_sections('1. Identificação\n'+'<&😀'*2200)
        self.assertTrue(all(len(p.encode('utf-16-le'))//2<=3300 for p in parts))
        self.assertNotIn('<&', ''.join(parts))
    def test_sections(self):
        sections=section_map('DOSSIÊ AUTOMÓVEL\n1. Identificação\nAudi\n2. Quilometragem\nSem leituras')
        self.assertEqual(sections['1'],'1. Identificação\nAudi')
        self.assertEqual(sections['2'],'2. Quilometragem\nSem leituras')
    def test_summary_escapes_and_translates(self):
        text=summary_text('AB-12-CD',{'make':'A&B','engine':'Petrol'}, {}, '')
        self.assertIn('A&amp;B',text); self.assertIn('Gasolina',text)
        self.assertNotIn('A&B',text)


class Menu(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_audit.Flow.asyncSetUp
    update=test_audit.Flow.update
    replies=test_audit.Flow.replies
    async def make_report(self):
        u=self.update(PLATE); u.message.reply_photo=AsyncMock()
        with patch.dict('os.environ',{'MYCARPLATE_PERSONAL_USE':'1'}), patch('bot.plate_lookup.lookup',return_value=pl.normalize(FIXTURE,'AB12CD')):
            await bot.handle_text(u,self.ctx)
        return u
    def callback(self,token,section='1',uid=1):
        u=self.update('',uid); u.callback_query=NS(data=f'view:{token}:{section}',from_user=NS(id=uid),message=u.message,answer=AsyncMock())
        return u
    async def test_dashboard_no_wall_of_text(self):
        u=await self.make_report(); text=self.replies(u)
        u.message.reply_photo.assert_awaited_once()
        self.assertIn('8 300 €',text); self.assertNotIn('Marca: Renault',text)
        self.assertNotIn(FIXTURE['vin'],text)
        self.assertTrue(any('reply_markup' in c.kwargs for c in u.message.reply_text.await_args_list))
    async def test_section_without_new_api_call(self):
        await self.make_report(); token=self.ctx.user_data['report_view']['token']; u=self.callback(token)
        with patch('bot.plate_lookup.lookup') as lookup:
            await bot.handle_callback(u,self.ctx); lookup.assert_not_called()
        self.assertIn('Marca: Renault',self.replies(u)); self.assertNotIn('3. Avaliação de mercado',self.replies(u))
    async def test_all_details(self):
        await self.make_report(); u=self.callback(self.ctx.user_data['report_view']['token'],'all')
        await bot.handle_callback(u,self.ctx); self.assertIn('7. Verificações antes da compra',self.replies(u))
    async def test_invalid_token(self):
        await self.make_report(); u=self.callback('x'*22)
        await bot.handle_callback(u,self.ctx); u.message.reply_text.assert_not_awaited(); u.callback_query.answer.assert_awaited_once()
    async def test_lock_clears_details(self):
        await self.make_report(); token=self.ctx.user_data['report_view']['token']; bot._lock_session(self.ctx)
        self.assertNotIn('report_view',self.ctx.user_data)
        u=self.callback(token); await bot.handle_callback(u,self.ctx); u.message.reply_text.assert_not_awaited()
    async def test_changed_vehicle_invalidates_menu(self):
        await self.make_report(); token=self.ctx.user_data['report_view']['token']; bot._select(self.ctx,1,'PLATE','ZZ-99-ZZ')
        u=self.callback(token); await bot.handle_callback(u,self.ctx); u.message.reply_text.assert_not_awaited()
    async def test_wrong_owner_cannot_open(self):
        import database as db
        await self.make_report(); db.grant_access(2); u=self.callback(self.ctx.user_data['report_view']['token'],uid=2)
        await bot.handle_callback(u,self.ctx); u.message.reply_text.assert_not_awaited()

if __name__=='__main__': unittest.main()
