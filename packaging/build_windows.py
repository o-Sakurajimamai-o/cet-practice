"""Build on Windows using a clean venv; seed/resources must be supplied separately."""
import os
import importlib.metadata
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from build_exe_stub import build_launcher_exe

PROJECT=Path(__file__).resolve().parents[1]
KEEP_ELECTRON_LOCALES={'zh-CN.pak','zh-TW.pak','en-US.pak'}


def bundle_electron_desktop(target: Path):
    """Bundle standalone Electron runtime + desktop app files inside <target>/desktop/."""
    electron_dist = PROJECT / 'desktop/node_modules/electron/dist'
    if not (electron_dist / 'electron.exe').is_file():
        raise RuntimeError(
            f'Missing Electron runtime at {electron_dist}. Run `npm --prefix desktop ci` first.'
        )
    dest = target / 'desktop'
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(electron_dist, dest)

    # Rename executable so Task Manager and shortcuts show CET-Practice-App.exe cleanly.
    (dest / 'electron.exe').replace(dest / 'CET-Practice-App.exe')

    # Trim unused Chromium locale packs (~25 MB saved) while keeping Chinese & English.
    locales_dir = dest / 'locales'
    if locales_dir.is_dir():
        for pak in locales_dir.glob('*.pak'):
            if pak.name not in KEEP_ELECTRON_LOCALES:
                pak.unlink()

    # Remove Electron's default demo app and install our desktop shell.
    default_asar = dest / 'resources/default_app.asar'
    if default_asar.is_file():
        default_asar.unlink()
    app_dir = dest / 'resources/app'
    app_dir.mkdir(parents=True, exist_ok=True)
    for rel in ['package.json', 'main.js', 'preload.js', 'splash.html']:
        shutil.copy2(PROJECT / 'desktop' / rel, app_dir / rel)
    shutil.copytree(PROJECT / 'desktop/assets', app_dir / 'assets', dirs_exist_ok=True)


def bundle_rust_desktop(target: Path):
    build_dir = Path(os.environ.get('CARGO_TARGET_DIR', PROJECT / 'build/rust-desktop')).resolve()
    cargo = shutil.which('cargo') or str(Path.home() / '.cargo/bin/cargo.exe')
    subprocess.run([cargo, 'build', '--locked', '--release', '--manifest-path',
                    str(PROJECT / 'desktop-rust/Cargo.toml'), '--target-dir', str(build_dir)],
                   cwd=PROJECT, check=True)
    dest = target / 'desktop'
    dest.mkdir(exist_ok=True)
    shutil.copy2(build_dir / 'release/cet-window.exe', dest / 'CET-Practice-App.exe')


def build(edition, with_desktop=True, electron=False):
    (PROJECT/'seed/release.json').write_text(json.dumps({'audio_edition':edition}),encoding='utf-8')
    if not (PROJECT/'frontend/dist/index.html').is_file():
        subprocess.run(['npm.cmd','ci','--no-audit','--no-fund'],cwd=PROJECT/'frontend',check=True)
        subprocess.run(['npm.cmd','run','build'],cwd=PROJECT/'frontend',check=True)
    if not (PROJECT/'seed/cet6.db').is_file(): raise RuntimeError('Provide the clean seed database first.')
    command=[sys.executable,'-m','PyInstaller','--noconfirm','--onedir','--console',
       '--name','CET-Practice','--distpath',str(PROJECT/'dist'),'--workpath',str(PROJECT/'build'),
       '--specpath',str(PROJECT/'packaging'),'--paths',str(PROJECT/'backend'),
       '--add-data',f'{PROJECT / "frontend/dist"}:frontend/dist',
       '--add-data',f'{PROJECT / "seed"}:seed',
       '--add-data',f'{PROJECT / "backend/app/data"}:app/data',
       '--hidden-import','uvicorn.logging','--hidden-import','uvicorn.loops.asyncio',
       '--hidden-import','uvicorn.protocols.http.h11_impl','--hidden-import','uvicorn.lifespan.on',
       '--copy-metadata','fastapi','--copy-metadata','opentelemetry-api',
       '--exclude-module','pymupdf','--exclude-module','fitz','--exclude-module','numpy',
       str(PROJECT/'packaging/launcher.py')]
    subprocess.run(command,cwd=PROJECT,check=True)
    target=PROJECT/'dist/CET-Practice'
    if with_desktop:
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
                        '--name', 'CET-Updater', '--distpath', str(target / '_internal'),
                        '--workpath', str(PROJECT / 'build'), '--specpath', str(PROJECT / 'packaging'),
                        str(PROJECT / 'packaging/windows_update.py')], cwd=PROJECT, check=True)
        (bundle_electron_desktop if electron else bundle_rust_desktop)(target)
        build_launcher_exe(target / '英语研习室.exe')
    for name in ['Start.bat','Start-App.bat','Start-Web.bat','Stop.bat','settings.json','README.md','THIRD_PARTY_NOTICES.md','LICENSE-NOTICE.md']:
        if (PROJECT/name).is_file(): shutil.copy2(PROJECT/name,target/name)
    shutil.copytree(PROJECT/'third_party_licenses',target/'third_party_licenses',dirs_exist_ok=True)
    if edition == 'WithAudio': shutil.copytree(PROJECT/'resources',target/'resources',dirs_exist_ok=True)
    (target/'data').mkdir(exist_ok=True)
    shutil.copy2(PROJECT/'data/README.txt',target/'data/README.txt')
    print('Portable output: '+str(target))

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--edition',choices=['WithAudio','NoAudio'],required=True)
    parser.add_argument('--no-desktop',action='store_true',help='Skip desktop shell')
    parser.add_argument('--electron',action='store_true',help='Use legacy Electron shell instead of Rust')
    parsed=parser.parse_args()
    build(parsed.edition, with_desktop=not parsed.no_desktop, electron=parsed.electron)
