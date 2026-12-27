"""Create a portable ZIP from the clean Windows build directory."""
import hashlib
import argparse
import json
import sys
import zipfile
from pathlib import Path
from fetch_release_data import verify_seed

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'backend'))
from app.version import APP_VERSION as VERSION
parser=argparse.ArgumentParser(); parser.add_argument('--edition',choices=['WithAudio','NoAudio'],required=True)
edition=parser.parse_args().edition
package = PROJECT / 'dist/CET-Practice'
assert (package / '英语研习室.exe').is_file()
assert (package / 'CET-Practice.exe').is_file()
assert (package / 'desktop/CET-Practice-App.exe').is_file()
if (package / 'desktop/resources').exists():
    assert (package / 'desktop/resources/app/main.js').is_file()
verify_seed(package / '_internal/seed/cet6.db')
assert len(list((package / 'resources').rglob('*.m4a'))) == (76 if edition == 'WithAudio' else 0)
assert not (package / 'data/cet6.db').exists()
output = PROJECT / 'release-assets'
output.mkdir(exist_ok=True)
archive = output / f'CET-Practice-v{VERSION}-Windows-x64-{edition}.zip'
with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
    for path in sorted(package.rglob('*')):
        if path.is_file():
            z.write(path, 'CET-Practice/' + path.relative_to(package).as_posix())
with archive.open('rb') as f:
    digest = hashlib.file_digest(f, 'sha256').hexdigest()
(output / f'SHA256-Windows-x64-{edition}.txt').write_text(f'{digest}  {archive.name}\n', encoding='utf-8')
(output / f'build-Windows-x64-{edition}.json').write_text(json.dumps({'version': VERSION, 'edition':edition, 'bytes': archive.stat().st_size, 'sha256': digest}, indent=2), encoding='utf-8')
print(f'Windows package: {archive.name} ({archive.stat().st_size} bytes) SHA256 {digest}')
