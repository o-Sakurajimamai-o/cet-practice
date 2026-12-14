"""Use the temporary draft seed or, after publication, the released Windows ZIP."""
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'backend'))
from app.version import APP_VERSION

DEFAULT_SEED_ASSET = 'CET-Practice-v1.5.0-Windows-x64-NoAudio.zip'
target = PROJECT / 'build-input'
target.mkdir(exist_ok=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download_asset_via_api(repo, asset_id, token, dest):
    url = f'https://api.github.com/repos/{repo}/releases/assets/{asset_id}'
    req = urllib.request.Request(url, headers={
        'Authorization': f'Bearer {token}',
        'Accept': 'application/octet-stream',
        'User-Agent': 'CET-Practice-CI'
    })
    opener = urllib.request.build_opener(NoRedirect)
    try:
        resp = opener.open(req, timeout=90)
    except urllib.error.HTTPError as err:
        if err.code in (301, 302, 303, 307, 308):
            resp = urllib.request.urlopen(err.headers['Location'], timeout=90)
        else:
            raise
    temp = dest.with_suffix('.part')
    with resp, temp.open('wb') as f:
        while chunk := resp.read(1024 * 1024):
            f.write(chunk)
    temp.replace(dest)


def get_asset_via_api(repo, token, release_tag, seed_asset):
    url = f'https://api.github.com/repos/{repo}/releases?per_page=50'
    req = urllib.request.Request(url, headers={
        'Authorization': f'Bearer {token}',
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'CET-Practice-CI'
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        releases = json.load(resp)
    for r in releases:
        tag = r.get('tag_name', '')
        if tag == release_tag:
            for asset in r.get('assets', []):
                if asset['name'] == seed_asset:
                    dest = (target / seed_asset).resolve()
                    assert dest.parent == target.resolve(), 'Invalid seed asset name'
                    print(f"Downloading {seed_asset} (asset ID {asset['id']}) from release {r.get('id')}...", flush=True)
                    download_asset_via_api(repo, asset['id'], token, dest)
                    return True
    return False


def main():
    release_tag = (os.environ.get('CET_RELEASE_TAG') or f'v{APP_VERSION}').strip()
    seed_asset = (os.environ.get('CET_SEED_ASSET') or DEFAULT_SEED_ASSET).strip()
    dest = (target / seed_asset).resolve()
    assert dest.parent == target.resolve(), 'Invalid seed asset name'
    if dest.is_file():
        print(f'Found existing build seed: {seed_asset}')
        return

    if seed_asset == DEFAULT_SEED_ASSET:
        url = f'https://github.com/o-Sakurajimamai-o/cet-practice/releases/download/v1.5.0/{seed_asset}'
        temp = dest.with_suffix('.part')
        with urllib.request.urlopen(url, timeout=90) as src, temp.open('wb') as out:
            shutil.copyfileobj(src, out)
        temp.replace(dest)
        return

    token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    repo = os.environ.get('GH_REPO') or os.environ.get('GITHUB_REPOSITORY', 'o-Sakurajimamai-o/cet-practice')

    if token:
        try:
            if get_asset_via_api(repo, token, release_tag, seed_asset):
                print('Retrieved a build seed via GitHub API; content hashes are checked separately.')
                return
        except Exception as e:
            print(f'API download failed: {e}', flush=True)

    result = subprocess.run(['gh', 'release', 'download', release_tag, '--pattern', seed_asset, '--dir', str(target)],
                            capture_output=True, text=True)
    if result.returncode == 0 and dest.is_file():
        print(f'Retrieved a build seed via gh CLI: {seed_asset}')
        return

    raise RuntimeError(f'Build seed {seed_asset} could not be downloaded from release {release_tag}.')


if __name__ == '__main__':
    main()
