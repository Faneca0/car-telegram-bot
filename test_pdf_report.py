import io
import unittest
from datetime import date
from PIL import Image
from pypdf import PdfReader
from pdf_report import render_pdf, filename


def extract(data):
    reader=PdfReader(io.BytesIO(data))
    return reader, '\n'.join(p.extract_text() for p in reader.pages)


class PDFReportTests(unittest.TestCase):
    def test_text_and_accents(self):
        reader,text=extract(render_pdf('AA-00-AA','1. Identificação\nCilindrada: 1 200 cm³\nPreço: 8 000 €\nSem informação de sinistros.\nA & B < C',generated_on=date(2026,11,27)))
        self.assertIn('AA-00-AA',text)
        self.assertIn('Identificação',text)
        self.assertIn('8 000 €',text)
        self.assertIn('A & B < C',text)
        self.assertIn('Sem informação de sinistros.',text)
        self.assertIn('27/11/2026',text)
    def test_dashboard(self):
        buf=io.BytesIO(); Image.new('RGB',(1080,1560),'navy').save(buf,format='PNG')
        reader,text=extract(render_pdf('AA-00-AA','1. Identificação\nDados fictícios',buf.getvalue()))
        self.assertEqual(len(reader.pages),2)
        self.assertTrue(len(reader.pages[0].images)>0)
        self.assertIn('Dados fictícios',text)
    def test_invalid_dashboard_falls_back(self):
        reader,text=extract(render_pdf('AA-00-AA','Texto completo',b'not png'))
        self.assertEqual(len(reader.pages),1)
        self.assertIn('Texto completo',text)
    def test_long_paginated(self):
        report='6. Histórico\n'+'\n'.join(f'Leitura documental {i:04d}: sem confirmação.' for i in range(160))
        reader,text=extract(render_pdf('AA-00-AA',report))
        self.assertGreater(len(reader.pages),2)
        for i in range(160): self.assertIn(f'{i:04d}: sem confirmação.',text)
    def test_long_word_and_controls(self):
        reader,text=extract(render_pdf('AA-00-AA','\x00'+('X'*2500)+'\nÚltima linha'))
        self.assertIn('Última linha',text)
    def test_empty_and_size(self):
        for bad in ('','   ','X'*150001,None):
            with self.assertRaises(ValueError): render_pdf('AA-00-AA',bad)
    def test_filename(self):
        self.assertEqual(filename('AA-00-AA'),'CarBot_AA-00-AA.pdf')
        self.assertNotIn('/',filename('../../bad'))

if __name__=='__main__': unittest.main()