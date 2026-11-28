import io
import unittest
from unittest.mock import patch, Mock
from PIL import Image
import clean_dashboard as cd
import plate_lookup as pl
import vehicle_photos as vp
import listing_history as lh
from test_visual_lookup import FIXTURE
from test_listing_history import TEXT, URL

class InvestigationTests(unittest.TestCase):
    def test_fractional_kw_drive_and_options(self):
        p=pl.normalize(dict(FIXTURE,powerKw=63.5,driveType='FWD',versionOptions=['1.2 TFSI','1.4 TFSI']),'AB12CD')
        rows=cd.blocks({}, {}, '', p)[0]['rows']
        self.assertIn(('Potência (kW)','63.5 kW'),rows)
        self.assertIn(('Tração','Dianteira'),rows)
        self.assertEqual([v for k,v in rows if k=='Versão possível'],['1.2 TFSI','1.4 TFSI'])
        self.assertNotIn('version',p['fields']); self.assertNotIn('color',p['fields'])
    def test_inferred_and_invalid_values(self):
        p=pl.normalize(dict(FIXTURE,powerKw=float('inf'),driveType='FWD',versionOptions=['A'],inferredFields=['driveType','versionOptions']),'AB12CD')
        for k in ('power_kw','drive_type','version_options'): self.assertNotIn(k,p['fields'])
    def test_targeted_search(self):
        with patch.object(vp,'enabled',return_value=True), patch.object(vp,'reserve_credit',return_value=True), patch.dict(vp.os.environ,{'TAVILY_API_KEY':'test'}), patch.object(vp.requests,'Session') as s:
            post=s.return_value.__enter__.return_value.post
            post.return_value.status_code=200; post.return_value.json.return_value={'results':[],'usage':{'credits':1}}
            self.assertEqual(vp.search('AL-31-EP','listings')[0],'ok')
            payload=post.call_args.kwargs['json']; self.assertEqual(payload['include_raw_content'],'text'); self.assertEqual(payload['search_depth'],'basic'); self.assertFalse(payload['auto_parameters']); self.assertIn('olx.pt',payload['include_domains'])
    def test_full_page_still_requires_identity(self):
        result={'results':[{'url':URL,'content':'generic','raw_content':TEXT}]}
        self.assertEqual(lh.extract([result],'AL31EP')[0]['km'],125000)
        self.assertEqual(lh.extract([result],'AL31ER'),[])
    def test_diagnostics(self):
        data={'results':[],'images':['https://example.com/a.jpg','https://example.com/b.jpg']}
        with patch.object(vp,'search',return_value=('ok',data)), patch.object(vp,'download_image',side_effect=[vp.ImageFetchError('http_403'),b'bad']), patch.object(vp,'verify_image',side_effect=RuntimeError):
            r=vp.collect('AL31EP')
        self.assertEqual(r['search_count'],4); self.assertEqual(r['errors'],{'http_403':1,'RuntimeError':1}); self.assertEqual(r['downloaded'],1); self.assertEqual(r['checked'],0)
    def test_private_redirect_blocked(self):
        conn=Mock(); conn.getresponse.return_value.status=302; conn.getresponse.return_value.getheader.return_value='http://127.0.0.1/a'
        with patch.object(vp,'public_ip',return_value='93.184.216.34'),patch.object(vp,'PinnedHTTPS',return_value=conn) as factory:
            with self.assertRaises(ValueError): vp.download_image('https://example.com/a')
            self.assertEqual(factory.call_count,1); conn.close.assert_called_once()
    def test_public_redirect(self):
        a,b=Mock(),Mock(); a.getresponse.return_value.status=302; a.getresponse.return_value.getheader.return_value='https://cdn.example.com/a.jpg'
        r=b.getresponse.return_value; r.status=200; r.getheader.side_effect=lambda k,*args: {'Content-Type':'image/jpeg','Content-Length':'3'}.get(k); r.read1.side_effect=[b'abc',b'']
        with patch.object(vp,'public_ip',return_value='93.184.216.34') as ip,patch.object(vp,'PinnedHTTPS',side_effect=[a,b]):
            self.assertEqual(vp.download_image('https://example.com/a'),b'abc'); self.assertEqual(ip.call_count,2)
    def test_second_ocr_pass(self):
        b=io.BytesIO(); Image.new('RGB',(320,200),'white').save(b,'PNG')
        with patch('pytesseract.image_to_string',side_effect=['unreadable','AL-31-EP']): self.assertTrue(vp.verify_image(b.getvalue(),'AL31EP'))

if __name__=='__main__': unittest.main()