import unittest
from unittest.mock import patch
import vin_international as vi
import history_sources as hs
import clean_dashboard as cd
VIN='1HGCM82633A004352'; OTHER='1HGCM82633A004353'
def payload(text,url='https://www.copart.com/lot/12345678'):
    return {'results':[{'url':url,'content':text}]}
class InternationalVIN(unittest.TestCase):
    def test_lot_and_km(self):
        rows=vi.extract(payload(f'VIN: {VIN}\nLot: 12345678\nOdometer: 10000 mi'),VIN)
        self.assertEqual(rows[0]['lot'],'12345678'); self.assertEqual(rows[0]['km'],16093)
    def test_wrong_vin(self):
        self.assertEqual(vi.extract(payload(f'VIN: {OTHER}\nLot: 12345678'),VIN),[])
    def test_mixed_vins(self):
        self.assertEqual(vi.extract(payload(f'VIN: {VIN}\nVIN: {OTHER}\nLot: 12345678'),VIN),[])
    def test_untrusted_domain(self):
        self.assertEqual(vi.extract(payload(f'VIN: {VIN}\nLot: 12345678','https://copart.com.example.org/lot/12345678'),VIN),[])
    def test_no_data_no_section(self):
        self.assertEqual(vi.extract(payload(f'VIN: {VIN}'),VIN),[])
        self.assertFalse(any(b['title']=='Registos públicos por VIN' for b in cd.blocks({}, {}, '',history={'vin_web':{'status':'ok','records':[]}})))
    def test_render_data(self):
        r=vi.extract(payload(f'VIN: {VIN}\nLot: 12345678'),VIN)
        b=cd.blocks({}, {}, '',history={'vin_web':{'status':'ok','records':r}})
        self.assertEqual(b[0]['rows'][0],('Registo VIN 1 · Leilão · Data por apurar','Lote 12345678'))
    def test_provider_only_never_sent(self):
        v,c=hs.independent_vin('PLATE','AB-12-CD',{},[],{'fields':{'vin':VIN}})
        with patch.object(vi,'lookup') as q,patch.object(hs,'recall_candidates',return_value={}):
            self.assertEqual(hs.collect(v,None,None,owner=True,conflict=c)['vin_web']['status'],'no_identity'); q.assert_not_called()
    def test_conflict_never_sent(self):
        with patch.object(vi,'lookup') as q,patch.object(hs,'recall_candidates',return_value={}):
            hs.collect(VIN,None,None,owner=True,conflict=True); q.assert_not_called()
    def test_authorized_independent_route(self):
        with patch.object(vi,'lookup',return_value={'status':'ok','records':[]}) as q,patch.object(hs,'recall_candidates',return_value={}),patch.object(hs,'auction_lookup',return_value={}),patch.object(hs,'mot_lookup',return_value={}),patch.object(hs,'flag',return_value=True):
            v,c=hs.independent_vin('PLATE','AB-12-CD',{'independent_vin_v5':VIN},[],{'fields':{'vin':VIN}})
            hs.collect(v,None,None,owner=True,conflict=c); q.assert_called_once_with(VIN)
    def test_quota_no_network(self):
        with patch.object(vi.vp,'enabled',return_value=True),patch.object(vi.vp,'reserve_credit',return_value=False),patch.object(vi.requests,'Session') as s:
            self.assertEqual(vi.lookup(VIN)['status'],'quota'); s.assert_not_called()
    def test_no_country_filter(self):
        with patch.object(vi.vp,'enabled',return_value=True),patch.object(vi.vp,'reserve_credit',return_value=True),patch.dict('os.environ',{'TAVILY_API_KEY':'fake'}),patch.object(vi.requests,'Session') as s:
            r=s.return_value.__enter__.return_value.post.return_value; r.status_code=200; r.json.return_value={'results':[],'usage':{'credits':1}}
            self.assertEqual(vi.lookup(VIN)['status'],'ok'); body=s.return_value.__enter__.return_value.post.call_args.kwargs['json']; self.assertEqual(body['query'],'"'+VIN+'"'); self.assertNotIn('country',body); self.assertEqual(body['search_depth'],'basic')
