"""Build and query the local SQLite mechanical catalogue."""
import argparse
import csv
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path

from eu_market import FUEL_CODES, normalized

ROOT = Path(__file__).resolve().parent / 'catalogues'
INDEX = ROOT / 'mechanical.sqlite3'
ADEME = ROOT / 'ademe_2026-11-15.csv'

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE source (id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL,
    reference_date TEXT NOT NULL, market TEXT NOT NULL, basis TEXT NOT NULL);
CREATE TABLE variant (id INTEGER PRIMARY KEY, make TEXT NOT NULL, model TEXT NOT NULL,
    version TEXT, generation TEXT, engine_code TEXT, family TEXT, cc INTEGER, kw NUMERIC,
    fuel TEXT NOT NULL, year_from INTEGER, year_to INTEGER, production_from TEXT, production_to TEXT,
    gearbox TEXT, gearbox_code TEXT, gears INTEGER, source_id TEXT NOT NULL REFERENCES source);
CREATE INDEX variant_model ON variant (make, model);
CREATE INDEX variant_family ON variant (family);
CREATE TABLE knowledge (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, family TEXT, make TEXT, model TEXT,
    generation TEXT, fuel TEXT, gearbox TEXT, production_from TEXT, production_to TEXT,
    component TEXT NOT NULL, symptom TEXT, consequence TEXT, check_text TEXT NOT NULL,
    months INTEGER, km INTEGER, first_months INTEGER, first_km INTEGER, operation TEXT,
    price_min NUMERIC, price_max NUMERIC, source_id TEXT NOT NULL REFERENCES source,
    confirmation TEXT NOT NULL, conditions TEXT NOT NULL, edition_year INTEGER, engine_cc INTEGER);
CREATE INDEX knowledge_family ON knowledge (family, make, model);
"""

CATALOGUE_FUELS = {
    'essence': 'petrol', 'gazole': 'diesel', 'electric': 'electric',
    'ess elec hnr': 'hybrid', 'ess elec hr': 'plug-in',
    'gaz elec hnr': 'hybrid', 'elec gazole hr': 'plug-in', 'elec essenc hr': 'plug-in', 'ess g p l': 'lpg',
}

VARIANT_COLUMNS = ('make', 'model', 'version', 'generation', 'engine_code', 'family', 'cc', 'kw', 'fuel',
                   'year_from', 'year_to', 'production_from', 'production_to', 'gearbox', 'gearbox_code',
                   'gears', 'source_id')
KNOWLEDGE_COLUMNS = ('kind', 'family', 'make', 'model', 'generation', 'fuel', 'gearbox', 'production_from',
                     'production_to', 'component', 'symptom', 'consequence', 'check_text', 'months', 'km',
                     'first_months', 'first_km', 'operation', 'price_min', 'price_max', 'source_id',
                     'confirmation', 'conditions', 'edition_year', 'engine_cc')


def number(value):
    try:
        amount = Decimal(str(value).replace(',', '.'))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount < 0:
        return None
    return int(amount) if amount == int(amount) else float(amount)


def brand(value):
    name = normalized(value)
    return {'mercedes benz': 'mercedes', 'vw': 'volkswagen', 'ds automobiles': 'ds', 'b m w': 'bmw', 'm g': 'mg'}.get(name, name)


def insert(db, table, columns, rows):
    marks = ','.join('?' for _ in columns)
    db.executemany(f'INSERT INTO {table} ({",".join(columns)}) VALUES ({marks})',
                   (tuple(row.get(key) for key in columns) for row in rows))


def ademe_variants():
    with ADEME.open(encoding='utf-8', newline='') as handle:
        for row in csv.DictReader(handle):
            fuel = CATALOGUE_FUELS.get(normalized(row['fuel'])) or FUEL_CODES.get(normalized(row['fuel']))
            if fuel and brand(row['make']) and normalized(row['model']):
                yield dict(row, make=brand(row['make']), model=normalized(row['model']), fuel=fuel,
                           gearbox={'automatique': 'automatic', 'manuelle': 'manual',
                                    'variation electrique': 'electric'}.get(normalized(row['gearbox'])),
                           cc=number(row['cc']) if fuel != 'electric' else None,
                           kw=number(row['kw']), gears=number(row['gears']), source_id='ademe')


def build(target=INDEX):
    seed = json.loads((ROOT / 'mechanical.json').read_text(encoding='utf-8'))
    fd, staged = tempfile.mkstemp(dir=target.parent, prefix='.mechanical-', suffix='.sqlite3')
    os.close(fd)
    try:
        with closing(sqlite3.connect(staged)) as db:
            with db:
                db.executescript(SCHEMA)
                insert(db, 'source', ('id', 'name', 'url', 'reference_date', 'market', 'basis'), seed['sources'])
                insert(db, 'variant', VARIANT_COLUMNS, seed['variants'])
                insert(db, 'variant', VARIANT_COLUMNS, ademe_variants())
                insert(db, 'knowledge', KNOWLEDGE_COLUMNS, seed['knowledge'])
                db.execute('PRAGMA user_version = 3')
            if db.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                raise ValueError('Catálogo SQLite inválido.')
        os.chmod(staged, 0o644)
        os.replace(staged, target)
    finally:
        Path(staged).unlink(missing_ok=True)


def connect(path=INDEX):
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    return db


def coverage(path=INDEX):
    with closing(connect(path)) as db:
        return {label: db.execute(query).fetchone()[0] for label, query in {
            'fabricantes': 'SELECT count(DISTINCT make) FROM variant',
            'variantes técnicas': 'SELECT count(*) FROM variant',
            'famílias': 'SELECT count(DISTINCT family) FROM variant',
            'problemas': "SELECT count(*) FROM knowledge WHERE kind='problem'",
            'planos': "SELECT count(*) FROM (SELECT DISTINCT family, make, model, generation, edition_year, fuel, engine_cc FROM knowledge WHERE kind='maintenance')",
            'operações': "SELECT count(*) FROM knowledge WHERE kind='maintenance'",
            'referências de custo': "SELECT count(*) FROM knowledge WHERE kind='cost'",
        }.items()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--build', action='store_true')
    args = parser.parse_args()
    if args.build:
        build()
    with closing(connect()) as index:
        if index.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            parser.exit(1, 'Catálogo SQLite inválido.\n')
    print(json.dumps(coverage(), ensure_ascii=False, indent=2))
