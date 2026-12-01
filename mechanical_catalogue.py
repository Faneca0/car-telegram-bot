"""Build and query the local SQLite mechanical catalogue."""
import argparse
import csv
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import re
import zipfile
from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path

from eu_market import FUEL_CODES, normalized

ROOT = Path(__file__).resolve().parent / 'catalogues'
INDEX = ROOT / 'mechanical.sqlite3'
ADEME = ROOT / 'ademe_2026-11-15.csv'
ADEME_ARCHIVE = ROOT / 'ademe_2015.zip'
ARCHIVE_SOURCE = 'https://www.data.gouv.fr/datasets/emissions-de-co2-et-de-polluants-des-vehicules-commercialises-en-france'
ARCHIVE_SHA256 = 'ffd87cbcb91392e4892bb514414234bfe4ddd83c52302e12f3434110ddcd315f'

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE source (id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL,
    reference_date TEXT NOT NULL, market TEXT NOT NULL, basis TEXT NOT NULL);
CREATE TABLE variant (id INTEGER PRIMARY KEY, make TEXT NOT NULL, model TEXT NOT NULL,
    version TEXT, generation TEXT, engine_code TEXT, family TEXT, cc INTEGER, kw NUMERIC,
    fuel TEXT NOT NULL, year_from INTEGER, year_to INTEGER, production_from TEXT, production_to TEXT,
    gearbox TEXT, gearbox_code TEXT, gears INTEGER, source_id TEXT NOT NULL REFERENCES source);
CREATE TABLE homologation_archive (cnit TEXT NOT NULL, tvv TEXT NOT NULL, make TEXT NOT NULL,
    model TEXT NOT NULL, version TEXT NOT NULL, energy_code TEXT NOT NULL, kw NUMERIC, gearbox_description TEXT, consumption NUMERIC, co2 INTEGER, min_mass INTEGER,
    UNIQUE (cnit, tvv, make, model, version, energy_code, kw, gearbox_description, consumption, co2, min_mass));
CREATE INDEX historical_tvv ON homologation_archive (make, model, tvv);
CREATE INDEX historical_cnit ON homologation_archive (cnit);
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



def archive_variants():
    with ADEME_ARCHIVE.open('rb') as raw:
        if hashlib.sha256(raw.read()).hexdigest() != ARCHIVE_SHA256:
            raise ValueError('O ficheiro ADEME histórico não corresponde à edição verificada.')
        raw.seek(0)
        with zipfile.ZipFile(raw) as archive:
            with archive.open('fic_etiq_edition_40-mars-2015.csv') as handle:
                reader = csv.DictReader(io.TextIOWrapper(handle, encoding='cp1252'), delimiter=';')
                for row in reader:
                    cnit = row['cnit'].strip().upper()
                    tvv = row['tvv'].strip().upper()
                    if not re.fullmatch(r'[A-Z0-9]{6,24}', cnit) or not tvv:
                        continue
                    yield (cnit, tvv, brand(row['lib_mrq_doss']), normalized(row['lib_mod_doss']),
                           row['dscom'].strip(), row['energ'].strip(), number(row['puiss_max']),
                           ' '.join(row['typ_boite_nb_rapp'].split()), number(row['conso_mixte']),
                           number(row['co2_mixte']), number(row['masse_ordma_min']))


def archive_matches(db, make, model, tvv):
    if not tvv or not make or not model:
        return []
    return db.execute(
        'SELECT DISTINCT version, kw, cnit, consumption, co2, min_mass, energy_code FROM homologation_archive '
        'WHERE make=? AND model=? AND tvv=? ORDER BY version, kw, cnit',
        (make, model, str(tvv).strip().upper()),
    ).fetchall()


def archive_candidates(db, make, model, fuel, kw):
    energy = {'diesel': 'GO', 'petrol': 'ES', 'electric': 'EL'}.get(fuel)
    if not make or not model or energy is None or kw is None:
        return []
    return db.execute(
        'SELECT DISTINCT version, kw, consumption, co2, min_mass FROM homologation_archive '
        'WHERE make=? AND model=? AND energy_code=? AND kw BETWEEN ? AND ? '
        'ORDER BY ABS(kw - ?), version, consumption, co2, min_mass LIMIT 5',
        (make, model, energy, kw - 2, kw + 2, kw),
    ).fetchall()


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
                db.executemany('INSERT OR IGNORE INTO homologation_archive VALUES (?,?,?,?,?,?,?,?,?,?,?)', archive_variants())
                db.execute('PRAGMA user_version = 5')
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
            'referências históricas ADEME': 'SELECT count(*) FROM homologation_archive',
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
