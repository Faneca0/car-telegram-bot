"""Owner-only diagnostics with no vehicle identifiers or credentials."""
import os
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import requests

import history_sources
import local_ai
import mechanical_catalogue
import vehicle_photos

ROOT = Path(__file__).resolve().parent


def report():
    lines = []
    try:
        version = subprocess.check_output(
            ['git', '-C', str(ROOT), 'rev-parse', '--short', 'HEAD'],
            stderr=subprocess.DEVNULL, text=True, timeout=3).strip()
        if re.fullmatch(r'[0-9a-f]{7,64}', version):
            lines.append(f'Revisão instalada · {version}')
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        coverage = mechanical_catalogue.coverage()
        lines.append('Catálogo mecânico · ' + ' · '.join(f'{key} {count}' for key, count in coverage.items()))
    except (OSError, sqlite3.Error):
        lines.append('Catálogo mecânico · indisponível')
    lines.append('Catálogo RappelConso · ' + ('presente' if history_sources.catalogue_path().is_file() else 'ausente'))
    lines.append(f'Espaço livre · {shutil.disk_usage(ROOT).free / 1024**3:.1f} GiB')
    lines.append('Tavily · ' + {'ok': 'configurado', 'disabled': 'desativado',
                                'missing_credentials': 'credenciais em falta'}[vehicle_photos.configuration_status()])
    lines.append('Tesseract · ' + ('presente' if shutil.which('tesseract') else 'ausente'))
    for label, flag, keys in (
        ('Apibara', 'APIBARA_FREE_ONLY', ('APIBARA_API_KEY',)),
        ('DVSA', 'DVSA_ENABLED', ('DVSA_API_KEY', 'DVSA_CLIENT_ID', 'DVSA_CLIENT_SECRET', 'DVSA_TOKEN_URL')),
        ('NHTSA vPIC adicional', 'CARBOT_VIN_DECODE', ()),
    ):
        state = 'desativado'
        if history_sources.flag(flag):
            state = 'configurado' if all(os.getenv(key, '').strip() for key in keys) else 'credenciais em falta'
        lines.append(f'{label} · {state}')
    state = 'desativado'
    if local_ai.enabled():
        state = 'indisponível'
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.post('http://127.0.0.1:11434/api/show', json={'model': local_ai.MODEL},
                                  allow_redirects=False, stream=True, timeout=(2, 3)) as response:
                    if response.ok and response.status_code == 200:
                        state = 'modelo configurado disponível'
                    elif response.status_code == 404:
                        state = 'modelo configurado em falta'
        except requests.RequestException:
            pass
    lines.append('Ollama · ' + state)
    return 'Estado privado do CarBot\n' + '\n'.join(lines)
