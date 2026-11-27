import unittest
from mechanical_pt import advice, enrich

class MechanicalTests(unittest.TestCase):
    def text(self,**data): return '\n'.join(advice({}, {'status':'ok','fields':data}))
    def test_puretech(self):
        self.assertIn('Família PureTech indicada',self.text(make='Peugeot',version='1.2 PureTech',engine_size=1199,fuel='Petrol',year=2019))
    def test_capacity_only(self):
        self.assertIn('Possível família PureTech',self.text(make='Citroën',engine_size=1199,fuel='Gasolina',year=2019))
    def test_other_brand(self):
        self.assertNotIn('PureTech',self.text(make='Audi',engine_size=1199,fuel='Petrol'))
    def test_blue(self):
        self.assertIn('outubro de 2017 a janeiro de 2023',self.text(make='Peugeot',version='1.5 BlueHDi',engine_size=1499,fuel='Diesel',year=2020))
    def test_diesel_wrong_capacity(self):
        self.assertNotIn('corrente das árvores',self.text(make='Peugeot',version='2.0 BlueHDi',engine_size=1997,fuel='Diesel',year=2020))
    def test_conflicting_fuel(self):
        self.assertNotIn('Família PureTech indicada',self.text(make='Peugeot',version='1.2 PureTech',engine_size=1199,fuel='Diesel'))
    def test_electric(self):
        self.assertIn('bateria de tração',self.text(make='Renault',fuel='Electric'))
    def test_no_mixing(self):
        text='\n'.join(advice({'make':'Peugeot','engine':'1.2 PureTech'}, {'status':'ok','fields':{'make':'Audi'}}))
        self.assertNotIn('PureTech',text)
    def test_idempotent_and_sections(self):
        report='1. Identificação\nX\n7. Verificações antes da compra\n• Travões'
        out=enrich(report,{'make':'Audi'})
        self.assertTrue(out.startswith('1. Identificação\nX\n7. Verificações antes da compra\n'))
        self.assertTrue(out.endswith('• Travões'))
        self.assertEqual(enrich(out,{}),out)
    def test_conflict(self):
        report='Divergência entre dados declarados e anteriores: engine.\n7. Verificações antes da compra\n'
        self.assertIn('suspensas',enrich(report,{'make':'Peugeot','engine':'1.2 PureTech'}))
    def test_no_section(self): self.assertEqual(enrich('other',{}),'other')
    def test_unknown_not_clean(self):
        self.assertIn('não significa ausência',self.text(make='Audi'))
    def test_urea(self):
        self.assertIn('Depósito de ureia',self.text(make='Peugeot',version='1.6 BlueHDi',fuel='Diesel',year=2018))
    def test_old_model(self):
        self.assertNotIn('Possível família PureTech',self.text(make='Peugeot',engine_size=1199,fuel='Petrol',year=2005))

if __name__=='__main__': unittest.main()
