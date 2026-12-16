"""Exercise read-only library paths using tiny, isolated fixtures."""
import json
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import tempfile
import unittest

from fastapi.testclient import TestClient

from adapters import MediaIndex
from review_service import build_app
from storage_volume import MediaVolume


class ReadOnlyLibrary(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        mount = base / 'drive'
        self.root = mount / 'Media' / 'MovieNight'
        self.directory = self.root / 'Movies'
        self.directory.mkdir(parents=True)
        self.state = base / 'state'
        self.state.mkdir()
        self.row = dict(target=str(mount), uuid='test-disk', fstype='ntfs3',
                        options='ro,nosuid,nodev,noexec,relatime')
        self.usage = SimpleNamespace(total=8_000_000_000_000, free=1_000_000_000_000)
        self.volume = MediaVolume(self.root, mount, 'test-disk',
                                  lambda _: self.row, lambda _: self.usage)
        app, self.controller = build_app(self.state, 'http://testserver',
                                         downloads=True, provider=object(),
                                         volume=self.volume, server_delete=True)
        self.addCleanup(self.controller.close)
        self.index = self.controller.index
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.client.headers['X-AFZ-Review-Principal'] = 'billing-owner'
        self.file = self.directory / 'tt99991.mkv'
        self.file.write_bytes(b'fixture!')
        self.catalog = '/movie-night/catalog/movie/downloaded.json'
        self.url = '/movie-night/media/tt99991'
        with sqlite3.connect(self.index.db) as db:
            db.execute('INSERT INTO media VALUES (?,?,?,?,?,?)',
                       ('tt99991', self.file.name,
                        json.dumps(dict(title='Fixture', year=2026)), 8, 'a' * 64, 1))

    def test_listing_head_and_range_on_read_only(self):
        for mode in ('ro', 'rw'):
            self.row['options'] = mode + ',nodev'
            self.assertEqual(self.client.get(self.catalog).json(), {'metas': [
                dict(id='tt99991', type='movie', name='Fixture', releaseInfo='2026')]})
            response = self.client.head(self.url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['Content-Length'], '8')
            self.assertEqual(response.content, b'')
            response = self.client.get(self.url, headers={'Range': 'bytes=1-3'})
            self.assertEqual((response.status_code, response.content), (206, b'ixt'))
        self.client.headers.clear()
        self.assertIn(self.client.get(self.catalog).status_code, (401, 403))
        self.assertIn(self.client.head(self.url).status_code, (401, 403))

    def test_read_only_still_blocks_all_mutations(self):
        self.assertIsNone(self.volume.check_readable())
        for operation in (self.volume.check, self.volume.ensure, self.controller.free,
                          self.controller.worker.storage_guard, self.index.storage_guard,
                          lambda: self.index.publish('tt99991'),
                          lambda: self.index.register(None, None),
                          lambda: self.controller.delete_service._snapshot('tt99991')):
            with self.subTest(operation=operation):
                with self.assertRaisesRegex(ValueError, '8 TB drive unavailable'):
                    operation()
        self.assertEqual(self.file.read_bytes(), b'fixture!')
        self.row['options'] = 'rw,nodev'
        self.assertEqual(self.volume.check(), self.usage.free)

    def test_publishing_and_pending_checks_require_write(self):
        with sqlite3.connect(self.index.db) as db:
            db.execute('UPDATE media SET visible=0')
        self.assertEqual(self.index.metas(), [])
        self.assertEqual(self.client.get(self.url).status_code, 404)
        with self.assertRaises(ValueError):
            self.index.resolve('tt99991', include_pending=True)
        with self.assertRaises(ValueError):
            self.index.publish('tt99991')
        self.row['options'] = 'rw'
        self.assertEqual(self.index.resolve('tt99991', include_pending=True), self.file)
        self.index.publish('tt99991')
        self.assertEqual(self.index.resolve('tt99991'), self.file)

    def test_mount_identity_and_size_still_required(self):
        self.assertEqual(self.index.resolve('tt99991'), self.file)
        original = self.row.copy()
        for change in (dict(target='/'), dict(uuid='wrong'), dict(fstype='other'),
                       dict(options='rw,ro'), dict(options=''), dict(options='errors=remount-ro')):
            with self.subTest(change=change):
                self.row.update(change)
                with self.assertRaises(ValueError):
                    self.index.resolve('tt99991')
                self.row.update(original)
        self.usage.total = 500_000_000_000
        with self.assertRaises(ValueError):
            self.index.metas()

    def test_unknown_untrusted_and_missing_files(self):
        self.assertIsNone(self.index.resolve('tt99992'))
        other = self.directory.parent / 'other.mkv'
        other.write_bytes(b'outside!')
        for filename in (str(other), '../other.mkv', 'missing.mkv'):
            with sqlite3.connect(self.index.db) as db:
                db.execute('UPDATE media SET filename=?', (filename,))
            self.assertEqual(self.index.metas(), [])
        with sqlite3.connect(self.index.db) as db:
            db.execute('UPDATE media SET filename=?', (self.file.name,))
        self.file.write_bytes(b'bad')
        self.assertEqual(self.index.metas(), [])
        self.file.unlink()
        self.file.symlink_to(other)
        self.assertEqual(self.index.metas(), [])

    def test_legacy_guard_still_applies(self):
        old = MediaIndex(self.index.db, self.root, self.volume.check)
        with self.assertRaises(ValueError):
            old.resolve('tt99991')


if __name__ == '__main__':
    unittest.main()
