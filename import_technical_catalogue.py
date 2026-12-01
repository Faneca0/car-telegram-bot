"""Normalize an authorized local technical CSV for the existing homologation reader."""
import argparse
import csv
import json
import os
from pathlib import Path
import tempfile

import technical_catalogues as catalogues
from eu_market import stamp
from portugal_costs import number


def convert(input_file, output, *, source, licence, published, columns, encoding, delimiter):
    if (source not in catalogues.SOURCES or not isinstance(columns, dict)
            or any(not isinstance(value, str) or not value.strip() for value in columns.values())
            or len(set(columns.values())) != len(columns)):
        raise ValueError('Fonte ou mapeamento de colunas inválido.')
    if not stamp(published) or not 2 <= len(licence.strip()) <= 80 or input_file.stat().st_size > catalogues.MAX_BYTES:
        raise ValueError('Data, licença ou tamanho inválidos.')
    rows = {}
    with input_file.open(encoding=encoding, newline='') as stream:
        reader = csv.DictReader(stream, delimiter=delimiter)
        required = {'make', 'model', 'approval', 'variant_version'}
        payload = {'fuel_consumption', 'consumption', 'engine_code'}
        fields = required | payload | {'cycle'}
        if not required <= columns.keys() or not (payload & columns.keys()) or not columns.keys() <= fields:
            raise ValueError('Mapeamento de colunas incompleto ou inválido.')
        if (len(set(reader.fieldnames or ())) != len(reader.fieldnames or ())
                or not set(columns.values()) <= set(reader.fieldnames or ())):
            raise ValueError('Cabeçalhos do CSV ambíguos ou incompatíveis com o mapeamento.')
        for record in reader:
            row = {key: (record.get(header) or '').strip() for key, header in columns.items()}
            if not catalogues.identity(row):
                continue
            for field in ('fuel_consumption', 'consumption'):
                value = number(row.pop(field, '').replace(',', '.'), 0.1, 100)
                if value is not None and row.get('cycle', '').upper() in ('NEDC', 'WLTP'):
                    row['cycle'] = row['cycle'].upper()
                    row[field] = str(value)
            if any(row.get(key) for key in payload):
                encoded = json.dumps(row, ensure_ascii=False, sort_keys=True)
                rows[encoded] = row
    if not rows:
        raise ValueError('Nenhuma referência utilizável. O catálogo anterior foi preservado.')
    contents = json.dumps({'schema_version': 1, 'source': source, 'license': licence,
                           'published_on': published, 'vehicles': list(rows.values())}, ensure_ascii=False)
    if len(contents.encode()) > catalogues.MAX_BYTES:
        raise ValueError('Catálogo normalizado acima do limite do leitor.')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=output.parent, delete=False) as handle:
        staged = Path(handle.name)
        try:
            handle.write(contents)
            handle.close()
            os.replace(staged, output)
        finally:
            staged.unlink(missing_ok=True)
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    parser.add_argument('json', type=Path)
    parser.add_argument('--source', choices=catalogues.SOURCES, required=True)
    parser.add_argument('--license', dest='licence', required=True, help='Licença confirmada para reutilização.')
    parser.add_argument('--published', required=True)
    parser.add_argument('--columns', required=True, type=json.loads, help='JSON de campo normalizado para cabeçalho CSV.')
    parser.add_argument('--encoding', choices=('utf-8-sig', 'cp1252', 'iso-8859-1'), default='utf-8-sig')
    parser.add_argument('--delimiter', choices=(';', ',', '\t'), default=';')
    args = parser.parse_args()
    print(convert(args.csv, args.json, source=args.source, licence=args.licence,
                  published=args.published, columns=args.columns, encoding=args.encoding,
                  delimiter=args.delimiter))


if __name__ == '__main__':
    main()
