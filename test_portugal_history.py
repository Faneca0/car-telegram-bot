import tempfile
import unittest
from pathlib import Path

from reportlab.pdfgen import canvas

import analyzer
import clean_dashboard
import pdf_report
import portugal_history


class PortugalHistoryTests(unittest.TestCase):
    def parse(self, lines):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'documento.pdf'
            pdf = canvas.Canvas(str(path))
            for i, line in enumerate(lines):
                pdf.drawString(36, 790 - i * 18, line)
            pdf.save()
            return analyzer.parse_pdf_detailed(str(path), enable_ocr=False)

    def test_inspection_rows_require_header_and_identity(self):
        lines = ['Relatório de inspeções técnicas', 'Matrícula: AB-12-CD', 'Data | Quilometragem',
                 '11/09/2024 | 95 310 km', 'Fim da tabela', '11/09/2025 | 120 001 km']
        result = self.parse(lines)
        row, = result['events']
        self.assertEqual((row['date'], row['mileage'], row['plate']), ('2024-09-11', 95310, 'AB12CD'))
        self.assertFalse(row['verified'])
        self.assertEqual(self.parse(lines + ['Matrícula: AA-00-AA'])['events'], [])
        self.assertEqual(self.parse([line for line in lines if not line.startswith('Matrícula')])['events'], [])

    def test_insurance_uses_explicit_dates_only(self):
        result = self.parse(['Declaração de historial de sinistros', 'Matrícula: AB-12-CD',
                             'Data da declaração: 2025-02-01', 'Data do sinistro: 10/01/2025'])
        self.assertEqual(result['pt_history_kind'], 'insurance')
        self.assertEqual(result['events'], [])
        self.assertEqual(portugal_history.claim_dates(result['full_text']), ['2025-01-10'])
        self.assertEqual(portugal_history.claim_dates('Sem sinistros entre 2020-01-01 e 2025-01-01.'), [])

    def test_dated_claim_reaches_independent_pdf(self):
        blocks = clean_dashboard.independent_pdf_blocks({}, {'pt_claims': ['2025-01-10']}, {})
        self.assertIn('2025-01-10', pdf_report.blocks_text(blocks))

    def test_explicit_approval_and_rejection_reach_the_independent_pdf(self):
        from foreign_history import inspection_rows
        result = self.parse(['Certidão de inspeções técnicas', 'Matrícula: AB-12-CD',
                             'Data | Quilometragem | Resultado',
                             '11/09/2024 | 95 310 km | Reprovado',
                             '18/09/2024 | 95 400 km | Aprovado'])
        rows = inspection_rows(result['events'])
        self.assertIn('Aprovada', rows[0][1])
        self.assertIn('Reprovada', rows[1][1])
        blocks = clean_dashboard.independent_pdf_blocks({}, {'document_inspections': rows}, {})
        self.assertIn('Reprovada', pdf_report.blocks_text(blocks))

    def test_registry_document_extracts_only_identity_matched_allowlisted_values(self):
        import document_specs
        lines = ['Certidão permanente do registo automóvel', 'Matrícula: AB-12-CD',
                 'Penhora: Em vigor', 'Reserva de propriedade: Sim', 'Apreensão: Não',
                 'Proprietário: Pessoa Teste', 'Código de acesso: segredo',
                 'Hipoteca: Titular Pessoa Teste']
        result = self.parse(lines)
        self.assertEqual(result['pt_history_kind'], 'registry')
        self.assertEqual(result['events'], [])
        facts = document_specs.extract(result['full_text'], 'PLATE', 'AB-12-CD')
        self.assertEqual(facts, {'registry_attachment': 'Em vigor',
                                'registry_title_reservation': 'Sim', 'registry_seizure': 'Não'})
        self.assertEqual(document_specs.extract('\n'.join(lines[1:]), 'PLATE', 'AB-12-CD'), {})
        self.assertEqual(document_specs.extract(result['full_text'], 'PLATE', 'AA-00-AA'), {})
        rows = document_specs.display([{'event_type': 'Ficha documental: ' + key, 'details': value}
                                       for key, value in facts.items()])
        blocks = clean_dashboard.independent_pdf_blocks({}, {'document_specs': rows}, {})
        text = pdf_report.blocks_text(blocks)
        self.assertIn('Situação jurídica', text)
        self.assertIn('Penhora indicada · Em vigor', text)
        self.assertNotIn('Pessoa Teste', text)
        self.assertNotIn('segredo', text)
