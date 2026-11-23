import io
import stat
import unittest
import zipfile
from unittest.mock import patch

import backup


def archive(entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as zipped:
        for name, content in entries:
            zipped.writestr(name, content)
    return output.getvalue()


POST = '# A title\nDate: 2026-01-02 03:04:05\n' + '=' * 36 + '\n\nHello **world**!\n'


class BackupTests(unittest.TestCase):
    def test_original_export_format(self):
        posts, uploads = backup.parse_backup(archive([
            ('posts/a-title.md', POST), ('uploads/nested/image.png', b'image'),
        ]))
        self.assertEqual(posts[0]['slug'], 'a-title')
        self.assertEqual(posts[0]['title'], 'A title')
        self.assertEqual(posts[0]['content'], 'Hello **world**!\n')
        self.assertEqual(posts[0]['created_at'].isoformat(), '2026-01-02T03:04:05')
        self.assertEqual(str(uploads[0][0]), 'nested/image.png')
        self.assertEqual(uploads[0][1], b'image')

    def test_invalid_archives(self):
        for data in [b'not a zip', archive([('posts/test.md', 'broken')]),
                     archive([('posts/test.md', POST.replace('2026-01-02', 'bad-date'))]),
                     archive([('other.txt', 'unrelated')])]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                backup.parse_backup(data)

    def test_unsafe_paths(self):
        for name in ['../escape', '/absolute', 'uploads/../../escape', 'uploads/evil\\path', 'posts/INVALID.md']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                backup.parse_backup(archive([(name, POST)]))

    def test_symlink(self):
        entry = zipfile.ZipInfo('uploads/link')
        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaises(ValueError):
            backup.parse_backup(archive([(entry, '../outside')]))

    def test_limits(self):
        data = archive([('posts/a-title.md', POST)])
        with patch.object(backup, 'MAX_ARCHIVE_SIZE', 1), self.assertRaises(ValueError):
            backup.parse_backup(data)
        with patch.object(backup, 'MAX_EXPANDED_SIZE', 1), self.assertRaises(ValueError):
            backup.parse_backup(data)

    def test_conflicting_upload_paths(self):
        with self.assertRaises(ValueError):
            backup.parse_backup(archive([("uploads/folder", b"file"), ("uploads/folder/image.png", b"image")]))

    def test_empty_backup_is_valid(self):
        self.assertEqual(backup.parse_backup(archive([])), ([], []))


if __name__ == '__main__':
    unittest.main()
