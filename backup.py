"""Read the Markdown ZIP format produced by the blog's backup exporter."""
import io
import re
import stat
import zipfile
from datetime import datetime
from pathlib import PurePosixPath

MAX_ARCHIVE_SIZE = 50 * 1024 * 1024
MAX_EXPANDED_SIZE = 200 * 1024 * 1024


def parse_backup(data):
    posts, uploads = [], []
    if len(data) > MAX_ARCHIVE_SIZE:
        raise ValueError('Choose a ZIP file smaller than 50 MB.')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 5000 or sum(e.file_size for e in entries) > MAX_EXPANDED_SIZE:
                raise ValueError('This backup exceeds the restore size limit.')
            seen = set()
            for entry in entries:
                path = PurePosixPath(entry.filename)
                if (path.is_absolute() or '..' in path.parts or '\\' in entry.filename
                        or ':' in entry.filename or '\x00' in entry.filename
                        or stat.S_ISLNK(entry.external_attr >> 16)):
                    raise ValueError('This backup contains an unsafe file path.')
                if entry.is_dir():
                    continue
                if entry.filename in seen:
                    raise ValueError('This backup contains duplicate file names.')
                seen.add(entry.filename)
                if len(path.parts) == 2 and path.parts[0] == 'posts' and path.suffix == '.md':
                    slug = path.stem
                    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', slug):
                        raise ValueError('This backup contains an invalid post URL.')
                    text = archive.read(entry).decode('utf-8')
                    match = re.match(r'\A# (.*?)\r?\nDate: ([^\r\n]+)\r?\n={36}\r?\n\r?\n', text, re.S)
                    if not match or not match[1].strip():
                        raise ValueError('A post is missing its title or backup metadata.')
                    posts.append(dict(slug=slug, title=match[1], created_at=datetime.fromisoformat(match[2]), content=text[match.end():]))
                elif len(path.parts) >= 2 and path.parts[0] == 'uploads':
                    uploads.append((path.relative_to('uploads'), archive.read(entry)))
                else:
                    raise ValueError('Choose a backup exported by this blog (posts/ and uploads/).')
    except (zipfile.BadZipFile, UnicodeDecodeError, RuntimeError, NotImplementedError, EOFError) as exc:
        raise ValueError('This file is not a readable blog backup ZIP.') from exc
    upload_paths = {path for path, _ in uploads}
    if any(parent in upload_paths for path in upload_paths for parent in path.parents):
        raise ValueError("This backup contains conflicting upload paths.")
    return posts, uploads
