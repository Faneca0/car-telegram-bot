import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from PIL import Image
import vehicle_photos as vp


class PhotosTests(unittest.TestCase):
    def test_exact(self):
        for text in ('AL-31-EP','AL31EP','AL 31 EP','Matrícula: AL–31–EP.'):
            self.assertTrue(vp.plate_match(text,'AL-31-EP'))
        for text in ('AL-31-ER','XAL31EP','AL31EP7','AL\n31\nEP'):
            self.assertFalse(vp.plate_match(text,'AL-31-EP'))

    def test_invalid_plate(self):
        with self.assertRaises(ValueError): vp.plate_value('random')

    def test_disabled(self):
        with patch.dict(os.environ,{},clear=True), patch.object(vp,'reserve_credit') as reserve:
            self.assertEqual(vp.search('AL31EP')[0],'disabled'); reserve.assert_not_called()

    def test_quota(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{'TAVILY_QUOTA_DB':str(Path(d)/'quota.db'),'TAVILY_CREDIT_LIMIT':'2'}):
            self.assertTrue(vp.reserve_credit()); self.assertTrue(vp.reserve_credit()); self.assertFalse(vp.reserve_credit())

    def test_request(self):
        with patch.object(vp,'enabled',return_value=True), patch.object(vp,'reserve_credit',return_value=True), patch.dict(os.environ,{'TAVILY_API_KEY':'test-key'}), patch.object(vp.requests,'Session') as s:
            session=s.return_value.__enter__.return_value
            response=session.post.return_value; response.status_code=200; response.json.return_value={'results':[],'usage':{'credits':1}}
            self.assertEqual(vp.search('AL31EP')[0],'ok')
            args=session.post.call_args.kwargs
            self.assertEqual(args['json']['search_depth'],'basic'); self.assertFalse(args['json']['auto_parameters']); self.assertFalse(args['allow_redirects']); self.assertTrue(args['json']['include_images']); self.assertEqual(args['headers']['Authorization'],'Bearer test-key')
            response.status_code=401
            self.assertEqual(vp.search('AL31EP')[0],'auth')

    def test_private_url(self):
        for url in ('http://example.com/a','https://user:pw@example.com/a','https://example.com:8080/a','file:///etc/passwd','https://localhost/a'):
            with self.assertRaises(ValueError): vp.public_url(url)
        with patch.object(vp.socket,'getaddrinfo',return_value=[(None,None,None,None,('127.0.0.1',443))]):
            with self.assertRaises(ValueError): vp.public_ip('example.com')

    def test_candidates(self):
        a={'results':[{'title':'AL31EP','url':'https://example.com/ad','images':[{'url':'https://cdn.example.com/a.jpg'}]},{'title':'AL31ER','url':'https://example.com/no','images':[{'url':'https://cdn.example.com/b.jpg'}]}],'images':['https://cdn.example.com/a.jpg','https://cdn.example.com/c.jpg']}
        items,mentions=vp.candidates([a],'AL31EP')
        self.assertEqual(mentions,1); self.assertEqual(items,[('https://cdn.example.com/a.jpg','example.com'),('https://cdn.example.com/c.jpg','cdn.example.com')])

    def test_verify(self):
        b=io.BytesIO(); Image.new('RGB',(400,200),'white').save(b,'PNG')
        with patch('pytesseract.image_to_string',return_value='AL-31-EP'):
            self.assertTrue(vp.verify_image(b.getvalue(),'AL31EP').startswith(b'\xff\xd8'))
        with patch('pytesseract.image_to_string',return_value='AL-31-ER'):
            self.assertIsNone(vp.verify_image(b.getvalue(),'AL31EP'))

    def test_collect(self):
        a={'results':[],'images':['https://example.com/a.jpg','https://example.com/b.jpg','https://example.com/c.jpg']}
        with patch.object(vp,'search',return_value=('ok',a)) as search, patch.object(vp,'download_image',side_effect=[b'a',b'a',b'c']), patch.object(vp,'verify_image',side_effect=[b'jpeg',None]):
            result=vp.collect('AL31EP')
        self.assertEqual(search.call_count,4); self.assertEqual(len(result['photos']),1); self.assertEqual(result['checked'],2)

    def test_stop_on_auth(self):
        with patch.object(vp,'search',return_value=('auth',{})) as search:
            result=vp.collect('AL31EP')
        self.assertEqual(search.call_count,1); self.assertEqual(result['status'],'auth'); self.assertIn('chave rejeitada',vp.summary(result))

    def test_partial(self):
        with patch.object(vp,'search',side_effect=[('ok',{'results':[]}),('quota',{})]):
            result=vp.collect('AL31EP')
        self.assertEqual(result['status'],'partial'); self.assertIn('Pesquisa parcial',vp.summary(result))

    def test_no_credits_no_network(self):
        with patch.object(vp,'enabled',return_value=True), patch.object(vp,'reserve_credit',return_value=False), patch.object(vp.requests,'Session') as s:
            self.assertEqual(vp.search('AL31EP')[0],'quota'); s.assert_not_called()

    def test_history_keeps_only_dates_from_matching_listing_pages(self):
        image = 'https://cdn.example.com/car.jpg'
        listing = 'https://www.olx.pt/d/anuncio/car'
        payload = {'results': [{'url': listing,
                               'content': 'Matrícula: AL-31-EP\nPreço: 5000 €\nPublicado em: 2024-01-03',
                               'images': [image]}], 'images': [image]}
        with patch.object(vp, 'search', return_value=('ok', payload)), \
             patch.object(vp, 'download_image', return_value=b'image'), \
             patch.object(vp, 'verify_image', return_value=b'verified'):
            result = vp.collect('AL31EP')
        self.assertEqual(len(result['photos']), 1)
        self.assertEqual(result['photos'][0]['published_on'], '2024-01-03')
        self.assertEqual(result['photos'][0]['listing_url'], 'https://olx.pt/d/anuncio/car')


if __name__=='__main__': unittest.main()
