"""Route checks use a fake database and temporary uploads, never live blog data."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

import main
from test_backup import archive, POST


class RestoreRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.client.cookies.set('admin_password', main.ADMIN_PASSWORD)
        self.temp = tempfile.TemporaryDirectory()
        self.previous = os.getcwd()
        os.chdir(self.temp.name)
        Path('static/uploads').mkdir(parents=True)

    def tearDown(self):
        os.chdir(self.previous)
        self.temp.cleanup()
        self.client.close()

    def test_authentication_required(self):
        self.client.cookies.clear()
        with patch.object(main.database, 'restore_posts', new_callable=AsyncMock) as restore:
            response = self.client.post('/admin/restore', files={'file': ('backup.zip', archive([]))})
            self.assertEqual(response.status_code, 401)
            restore.assert_not_called()

    def test_rejects_before_writing(self):
        with patch.object(main.database, 'restore_posts', new_callable=AsyncMock) as restore:
            response = self.client.post('/admin/restore', files={'file': ('bad.zip', archive([
                ('uploads/valid.png', b'data'), ('../escape', b'bad'),
            ]))})
            self.assertEqual(response.status_code, 400)
            restore.assert_not_called()
            self.assertFalse(Path('static/uploads/valid.png').exists())

    def test_restore_preserves_existing_images(self):
        Path('static/uploads/existing.png').write_bytes(b'original')
        with patch.object(main.database, 'restore_posts', new_callable=AsyncMock, return_value=1) as restore:
            response = self.client.post('/admin/restore', files={'file': ('backup.zip', archive([
                ('posts/a-title.md', POST), ('uploads/existing.png', b'replacement'), ('uploads/nested/new.png', b'new'),
            ]))})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['restored'], 1)
            self.assertEqual(Path('static/uploads/existing.png').read_bytes(), b'original')
            self.assertEqual(Path('static/uploads/nested/new.png').read_bytes(), b'new')
            self.assertEqual(restore.await_args.args[0][0]['slug'], 'a-title')

    def test_download_restore_round_trip(self):
        post = dict(slug='a-title', title='A title', content='Original\n\nBody', created_at='2026-01-02 03:04:05')
        Path('static/uploads/nested').mkdir()
        Path('static/uploads/nested/image.png').write_bytes(b'image')
        with patch.object(main.database, 'get_posts', new_callable=AsyncMock, return_value=[post]):
            response = self.client.get('/admin/backup')
        self.assertEqual(response.status_code, 200)
        posts, uploads = main.parse_backup(response.content)
        self.assertEqual(posts[0]['content'], post['content'])
        self.assertEqual(str(uploads[0][0]), 'nested/image.png')


class DatabaseRestoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_posts_are_not_overwritten(self):
        collection = SimpleNamespace(update_one=AsyncMock(side_effect=[SimpleNamespace(upserted_id='new'), SimpleNamespace(upserted_id=None)]))
        posts, _ = main.parse_backup(archive([('posts/a-title.md', POST)]))
        with patch.object(main.database, 'posts_collection', collection):
            self.assertEqual(await main.database.restore_posts(posts), 1)
            self.assertEqual(await main.database.restore_posts(posts), 0)
        query, update = collection.update_one.await_args.args
        self.assertEqual(query, {'slug': 'a-title'})
        self.assertEqual(list(update), ['$setOnInsert'])
        self.assertEqual(update['$setOnInsert']['created_at'], posts[0]['created_at'])


if __name__ == '__main__':
    unittest.main()
