"""Compile the native Windows GUI launcher stub (英语研习室.exe) via built-in .NET csc.exe."""
from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = PROJECT / 'packaging' / 'launcher_stub.cs'
DEFAULT_ICON = PROJECT / 'desktop' / 'assets' / 'icon.ico'
DEFAULT_OUTPUT = PROJECT / '英语研习室.exe'


def find_csc() -> Path:
    windir = Path(os.environ.get('WINDIR') or os.environ.get('SystemRoot') or r'C:\Windows')
    candidates = [
        windir / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319' / 'csc.exe',
        windir / 'Microsoft.NET' / 'Framework' / 'v4.0.30319' / 'csc.exe',
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError(
        'Could not locate .NET Framework 4.x csc.exe (checked: '
        + ', '.join(str(c) for c in candidates)
        + ')'
    )


def build_launcher_exe(
    output_path: Path | str | None = None,
    *,
    source_path: Path | str = DEFAULT_SOURCE,
    icon_path: Path | str = DEFAULT_ICON,
) -> Path:
    csc = find_csc()
    src = Path(source_path).resolve()
    icon = Path(icon_path).resolve()
    out = Path(output_path).resolve() if output_path is not None else DEFAULT_OUTPUT.resolve()

    if not src.is_file():
        raise FileNotFoundError(f'Launcher stub source not found: {src}')
    if not icon.is_file():
        raise FileNotFoundError(f'App icon not found: {icon}')

    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(csc),
        '/nologo',
        '/target:winexe',
        '/optimize+',
        '/utf8output',
        f'/win32icon:{icon}',
        '/reference:System.Windows.Forms.dll',
        f'/out:{out}',
        str(src),
    ]
    subprocess.run(cmd, cwd=PROJECT, check=True)
    if not out.is_file():
        raise RuntimeError(f'csc.exe succeeded but output file is missing: {out}')
    print(f'Built launcher exe: {out} ({out.stat().st_size} bytes)')
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description='Compile Windows native GUI launcher stub (英语研习室.exe).')
    parser.add_argument(
        '--out',
        type=Path,
        default=DEFAULT_OUTPUT,
        help='Output .exe path (default: <project>/英语研习室.exe)',
    )
    parser.add_argument(
        '--icon',
        type=Path,
        default=DEFAULT_ICON,
        help='Win32 icon .ico path (default: desktop/assets/icon.ico)',
    )
    args = parser.parse_args()
    build_launcher_exe(args.out, icon_path=args.icon)


if __name__ == '__main__':
    main()
