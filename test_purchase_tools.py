from unittest import TestCase

import purchase_tools


def block(title, rows):
    return {'title': title, 'rows': rows, 'note': ''}


class PurchaseToolsTests(TestCase):
    def test_comparison_keeps_missing_values_and_excludes_unlisted_fields(self):
        facts = purchase_tools.comparison_facts([
            block('Ficha técnica', [('VIN', 'protected')]),
            block('Avaliação de compra', [('Cobertura', '2 fontes')]),
        ])
        result = purchase_tools.comparison_text([('AA-00-AA', facts), ('BB-11-BB', {})])
        self.assertIn('BB-11-BB · Por apurar', result)
        self.assertNotIn('protected', result)

    def test_workshop_only_keeps_relevant_sections(self):
        blocks = purchase_tools.workshop_blocks([
            block('Mercado', [('Preço', '10 000 €')]),
            block('Verificações dirigidas · danos declarados', [('Inundação', 'Pedir peritagem')]),
        ])
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]['rows'], [('Inundação', 'Pedir peritagem')])

    def test_compare_does_not_infer_costs_for_the_other_vehicle(self):
        facts = purchase_tools.comparison_facts([
            block('Custos de propriedade · projeção', [('1 ano', '12 000 € · subtotal conhecido')]),
        ])
        result = purchase_tools.comparison_text([('AA-00-AA', facts), ('BB-11-BB', {})])
        self.assertIn('AA-00-AA · 12 000 € · subtotal conhecido', result)
        self.assertIn('BB-11-BB · Por apurar', result)
