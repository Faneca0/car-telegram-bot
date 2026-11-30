"""Exercise the Ubuntu updater against real Git/SQLite and a simulated service."""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import closing
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / 'deploy/update-ubuntu.sh'
BUNDLE_SCRIPT = SCRIPT.with_name('install-bundle.sh')


@unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('flock'), 'Requer Linux com flock')
class UpdateUbuntu(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.remote = self.base / 'remote'
        self.root = self.base / 'carbot'
        self.bin = self.base / 'bin'
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}', XDG_STATE_HOME=str(self.base / 'state'),
                        TEST_ROOT=str(self.root), TEST_BASE=str(self.base), TEST_PYTHON=sys.executable,
                        CARBOT_SYSTEMD_SCOPE='user', CARBOT_REFRESH_CATALOGUE='0',
                        GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
                        GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid')
        self.run_git('init', str(self.remote))
        self.run_git('-C', str(self.remote), 'symbolic-ref', 'HEAD', 'refs/heads/main')
        (self.remote / 'bot.py').write_text('VERSION = 1\n')
        (self.remote / 'requirements.txt').touch()
        (self.remote / '.gitignore').write_text('.env\n.venv/\n*.db\n')
        self.run_git('-C', str(self.remote), 'add', '.')
        self.run_git('-C', str(self.remote), 'commit', '-m', 'base')
        self.run_git('clone', str(self.remote), str(self.root))
        (self.remote / 'bot.py').write_text('VERSION = 2\n')
        self.run_git('-C', str(self.remote), 'commit', '-am', 'upgrade')
        (self.root / '.env').write_text('PRIVATE=fixture\n')
        python = self.root / '.venv/bin/python'
        python.parent.mkdir(parents=True)
        python.write_text('#!/bin/sh\nprintf "%s\\n" "$TEST_BASE/bin/carbot-python"\n')
        python.chmod(0o700)
        (self.root / '.venv/previous').touch()
        self.db = self.root / 'car_reports.db'
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute('CREATE TABLE fixture (version INTEGER)')
            connection.execute('INSERT INTO fixture VALUES (1)')
        self.stub('tesseract', 'printf "%s\\n" eng por')
        self.stub('sleep', 'exit 0')
        self.stub('sudo', 'case "$1" in apt-get) exit 0 ;; *) exit 1 ;; esac')
        self.stub('carbot-python', r"""
            if [ "$*" = "-m ensurepip --version" ]; then exit 0; fi
            if [ "$1" = "-m" ] && [ "$2" = venv ]; then
                mkdir -p "$3/bin"
                printf '#!/bin/sh\nexit 0\n' > "$3/bin/python"
                chmod +x "$3/bin/python"
                exit 0
            fi
            exec "$TEST_PYTHON" "$@"
        """)
        self.stub('systemctl', r"""
            shift
            case "$1" in
                is-active) test ! -f "$TEST_BASE/stopped" ;;
                show) case "$3" in
                    --property=WorkingDirectory) printf '%s\n' "$TEST_ROOT" ;;
                    --property=ExecStart) printf 'path=%s/.venv/bin/python ;\n' "$TEST_ROOT" ;;
                esac ;;
                stop) touch "$TEST_BASE/stopped" ;;
                start) if [ -f "$TEST_BASE/fail-start" ] && ! [ -f "$TEST_ROOT/.venv/previous" ]; then
                    "$TEST_PYTHON" -c 'import os,sqlite3; c=sqlite3.connect(os.environ["TEST_ROOT"]+"/car_reports.db"); c.execute("UPDATE fixture SET version=2"); c.commit()'
                    exit 1
                fi
                rm -f "$TEST_BASE/stopped" ;;
            esac
        """)

    def stub(self, name, script):
        path = self.bin / name
        path.write_text('#!/bin/sh\nset -eu\n' + textwrap.dedent(script) + '\n')
        path.chmod(0o700)

    def run_git(self, *args):
        subprocess.run(['git', *args], env=self.env, check=True, capture_output=True)

    def update(self):
        return subprocess.run(
            ['bash', str(SCRIPT), str(self.root), 'carbot.service', 'main'],
            env=self.env, capture_output=True, text=True, timeout=20,
        )

    def test_upgrade_preserves_configuration_and_saves_sqlite(self):
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'bot.py').read_text(), 'VERSION = 2\n')
        self.assertEqual((self.root / '.env').read_text(), 'PRIVATE=fixture\n')
        self.assertEqual(len(list(self.base.glob('state/carbot/backups/update.*/carbot.sqlite'))), 1)

    def test_failed_service_start_restores_checkout_venv_and_sqlite(self):
        (self.base / 'fail-start').touch()
        result = self.update()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Versão anterior reposta', result.stderr)
        self.assertEqual((self.root / 'bot.py').read_text(), 'VERSION = 1\n')
        self.assertTrue((self.root / '.venv/previous').is_file())
        self.assertFalse((self.base / 'stopped').exists())
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute('SELECT version FROM fixture').fetchone(), (1,))

    def test_local_bundle_uses_transactional_update(self):
        (self.remote / 'deploy').mkdir()
        shutil.copyfile(SCRIPT, self.remote / 'deploy/update-ubuntu.sh')
        self.run_git('-C', str(self.remote), 'add', 'deploy')
        self.run_git('-C', str(self.remote), 'commit', '-m', 'local release')
        self.run_git('-C', str(self.remote), 'branch', 'codex/carbot-v8-2')
        bundle = self.base / 'carbot-release.bundle'
        self.run_git('-C', str(self.remote), 'bundle', 'create', str(bundle), 'codex/carbot-v8-2')
        result = subprocess.run(
            ['bash', str(BUNDLE_SCRIPT), str(bundle), str(self.root), 'carbot.service'],
            env=self.env, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'bot.py').read_text(), 'VERSION = 2\n')
        self.assertTrue(list(self.base.glob('state/carbot/backups/update.*/carbot.sqlite')))
