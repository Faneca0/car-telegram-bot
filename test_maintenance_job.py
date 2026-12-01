from contextlib import closing
from pathlib import Path
import json
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import maintenance_job


class MaintenanceTests(TestCase):
    def test_backup_copies_committed_wal_and_can_restore_into_new_database(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source, copy, restored = (root / name for name in ('db', 'backup', 'restored'))
            with closing(sqlite3.connect(source)) as live:
                live.execute('PRAGMA journal_mode=WAL')
                live.execute('CREATE TABLE sample (value TEXT)')
                live.execute("INSERT INTO sample VALUES ('committed')")
                live.commit()
                maintenance_job.backup_database(source, copy)
            maintenance_job.backup_database(copy, restored)
            with closing(sqlite3.connect(restored)) as database:
                self.assertEqual(database.execute('SELECT value FROM sample').fetchall(), [('committed',)])

    def test_invalid_refresh_keeps_valid_previous_file(self):
        with TemporaryDirectory() as directory:
            live = Path(directory) / 'recalls.json'
            source = {'downloaded': '2024-01-01', 'records': [{'numero_fiche': 'A'}]}
            live.write_text(json.dumps(source))

            def download(rows):
                path = maintenance_job.history_sources.catalogue_path()
                path.write_text(json.dumps(dict(source, records=rows)))
                return len(rows)

            with patch.object(maintenance_job.history_sources, 'refresh_catalogue', side_effect=lambda: download([])):
                with self.assertRaises(ValueError):
                    maintenance_job.refresh_recalls(live)
            self.assertEqual(json.loads(live.read_text()), source)
            with patch.object(maintenance_job.history_sources, 'refresh_catalogue',
                              side_effect=lambda: download([{'numero_fiche': 'B'}])):
                self.assertEqual(maintenance_job.refresh_recalls(live), 1)
            self.assertEqual(json.loads(live.with_suffix('.previous.json').read_text()), source)
