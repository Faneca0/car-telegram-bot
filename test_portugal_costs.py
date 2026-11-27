import unittest, os
from datetime import date
from decimal import Decimal
from unittest.mock import patch
import portugal_costs as p

class PortugalCosts(unittest.TestCase):
    def setUp(self):
        p._cache.clear()
        self.env=patch.dict(os.environ,{'CARBOT_PT_COSTS':'1','CONNECTORS_ALLOW_EXTERNAL':'1'}); self.env.start(); self.addCleanup(self.env.stop)
    def test_price_localized(self):
        r=p.normalize_prices({'resultado':[{'Data':'2026-11-26','PrecoMedio':'1,699 €'}]},date(2026,11,27))
        self.assertEqual(r['price'],Decimal('1.699'))
    def test_future_stale_invalid(self):
        for day,val in [('2026-11-28',1.7),('2026-11-01',1.7),('2026-11-26','NaN')]:
            self.assertIsNone(p.normalize_prices({'resultado':[{'Data':day,'PrecoMedio':val}]},date(2026,11,27)))
    def test_conflicting_daily(self):
        self.assertIsNone(p.normalize_prices({'resultado':[{'Data':'2026-11-27','PrecoMedio':x} for x in [1.7,1.8]]},date(2026,11,27)))
    def test_no_network_when_disabled(self):
        with patch.dict(os.environ,{'CONNECTORS_ALLOW_EXTERNAL':'0'}),patch.object(p,'_get') as g:
            self.assertIsNone(p.fuel_price('diesel')); g.assert_not_called()
    def test_only_fuel_sent_cache(self):
        with patch.object(p,'_get',return_value={'resultado':[{'Data':date.today().isoformat(),'PrecoMedio':1.7}]}) as g:
            p.fuel_price('petrol'); p.fuel_price('petrol'); self.assertEqual(g.call_count,1)
            self.assertEqual(g.call_args.args[1]['idsTiposComb'],'3201'); self.assertNotIn('plate',g.call_args.args[1]); self.assertNotIn('vin',g.call_args.args[1])
    def test_tax_scenario(self):
        fields={'fuel':'petrol','engine_size':1200,'co2':120,'first_registration':'2016-01-01'}
        self.assertEqual(p.iuc_scenario(fields,2026)['NEDC'],Decimal('111.46'))
        self.assertIsNone(p.iuc_scenario(fields,2027)); self.assertIsNone(p.iuc_scenario(dict(fields,co2=None),2026))
    def test_tax_cycles(self):
        r=p.iuc_scenario({'fuel':'diesel','engine_size':1600,'co2':190,'first_registration':'2019-01-01'},2026)
        self.assertGreater(r['NEDC'],r['WLTP'])
    def test_costs_and_preserve_sections(self):
        report='1. Identificação\ncarro\n5. Custos de utilização — antigo\npreço fixo\n6. Acidentes\nNão apurado\n7. Verificações antes da compra\noriginal'
        with patch.object(p,'fuel_price',return_value={'date':'2026-11-26','price':Decimal('1.70')}):
            out=p.enrich(report,{}, {'status':'ok','fields':{'fuel':'Petrol'}})
        self.assertIn('1 530,00 € /ano',out); self.assertIn('6. Acidentes\nNão apurado',out); self.assertIn('original',out); self.assertNotIn('preço fixo',out); self.assertIn('não são defeitos conhecidos',out)
    def test_unavailable_no_fake_price(self):
        with patch.object(p,'_get',side_effect=ValueError('failure')):
            s='\n'.join(p.cost_lines({}, {'status':'ok','fields':{'fuel':'diesel'}}))
        self.assertIn('sem preço recente',s); self.assertNotIn('€/L',s)
