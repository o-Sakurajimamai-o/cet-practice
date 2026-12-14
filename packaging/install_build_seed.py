"""Install and independently audit the exact sanitized build seed."""
import hashlib
import os
from pathlib import Path
from zipfile import ZipFile
from audit_release_seed import audit
from fetch_release_data import verify_seed

DEFAULT_SEED_ASSET = 'CET-Practice-v1.5.0-Windows-x64-NoAudio.zip'
DEFAULT_SEED_SHA256 = '4abb942aa5ea5eedf4674b4e8385759a9c53ac1f3aac59e535e4e007edd49168'

root = Path(__file__).resolve().parents[1]
seed_asset = (os.environ.get('CET_SEED_ASSET') or DEFAULT_SEED_ASSET).strip()
expected_sha256 = (os.environ.get('CET_SEED_SHA256') or DEFAULT_SEED_SHA256).strip().lower()
archive = (root / 'build-input' / seed_asset).resolve()
assert archive.parent == (root / 'build-input').resolve(), 'Invalid seed asset name'
with archive.open('rb') as stream:
    actual_sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()
    assert actual_sha256 == expected_sha256, f'Seed SHA-256 mismatch: {actual_sha256} != {expected_sha256}'
with ZipFile(archive) as z:
    prefix = 'CET-Practice/_internal/' if seed_asset == DEFAULT_SEED_ASSET else ''
    names = {'seed/cet6.db', 'seed/import-report.json'}
    if not prefix:
        assert set(z.namelist()) == names
    for name in names:
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(z.read(prefix + name))
audit(root / 'seed/cet6.db')
verify_seed(root / 'seed/cet6.db')
