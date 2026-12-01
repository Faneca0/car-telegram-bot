"""Transactional maintenance for the vehicle database and public recall catalogue."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import tempfile

import history_sources


def check_database(connection):
    if connection.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise ValueError('Falha de integridade SQLite.')


def backup_database(source, destination):
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.sqlite-', dir=destination.parent)
    os.close(fd)
    temporary = Path(temporary)
    try:
        uri = source.resolve(strict=True).as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as original:
            with closing(sqlite3.connect(temporary, timeout=10)) as copy:
                original.backup(copy, pages=128)
                check_database(copy)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def validate_recalls(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    rows = data.get('records') if isinstance(data, dict) else None
    if not history_sources.day(data.get('downloaded') if isinstance(data, dict) else None):
        raise ValueError('Data do catálogo inválida.')
    ids = {row.get('numero_fiche') for row in rows
           if isinstance(row, dict) and isinstance(row.get('numero_fiche'), str)
           and row['numero_fiche'].strip()} if isinstance(rows, list) else set()
    if not 0 < len(ids) == len(rows) <= 10_000:
        raise ValueError('Catálogo sem referências válidas e distintas.')


def refresh_recalls(path):
    path = path.absolute()
    previous_env = os.environ.get('CARBOT_RECALL_CATALOGUE')
    with tempfile.TemporaryDirectory(prefix='.recalls-', dir=path.parent) as directory:
        staged = Path(directory) / 'rappelconso_catalogue.json'
        os.environ['CARBOT_RECALL_CATALOGUE'] = str(staged)
        try:
            count = history_sources.refresh_catalogue()
            validate_recalls(staged)
            if path.exists():
                retained = Path(directory) / 'previous.json'
                retained.write_bytes(path.read_bytes())
                os.chmod(retained, 0o600)
                os.replace(retained, path.with_suffix('.previous.json'))
            os.replace(staged, path)
        finally:
            if previous_env is None:
                os.environ.pop('CARBOT_RECALL_CATALOGUE', None)
            else:
                os.environ['CARBOT_RECALL_CATALOGUE'] = previous_env
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('backups', type=Path)
    parser.add_argument('--refresh-recalls', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    args.backups.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (args.backups / 'maintenance.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        today = datetime.now(timezone.utc).date().isoformat()
        backup_database(args.database, args.backups / f'carbot-{today}.sqlite3')
        copies = sorted(args.backups.glob('carbot-????-??-??.sqlite3'), reverse=True)
        for old in copies[14:]:
            old.unlink()
        print('Cópia SQLite criada e verificada.')
        if args.refresh_recalls:
            print(f'RappelConso atualizado · {refresh_recalls(history_sources.catalogue_path())} referências.')


if __name__ == '__main__':
    main()
