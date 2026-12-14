"""Standalone Windows updater. Run the copy staged by the local launcher."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time

# User data, settings, additional media and unrecognized files stay in place.
PROGRAM = ("desktop", "CET-Practice.exe", "_internal", "英语研习室.exe", "Start.bat",
           "Start-App.bat", "Start-Web.bat", "Stop.bat", "third_party_licenses",
           "THIRD_PARTY_NOTICES.md", "LICENSE-NOTICE.md", "README.md")


def swap(home, stage):
    incoming = stage / "CET-Practice"
    previous = stage / "previous"
    previous.mkdir(exist_ok=True)
    if (home / ".git").exists() or (home / "backend").exists():
        raise ValueError("Source checkout")
    if not all((incoming / name).exists() for name in PROGRAM):
        raise ValueError("Incomplete package")
    saved, installed = [], []
    try:
        for name in PROGRAM:
            if (home / name).exists():
                (home / name).rename(previous / name)
                saved.append(name)
        for name in PROGRAM:
            (incoming / name).rename(home / name)
            installed.append(name)
    except Exception:
        for name in reversed(installed):
            (home / name).rename(incoming / name)
        for name in reversed(saved):
            (previous / name).rename(home / name)
        raise


def main():
    import msvcrt
    stage = Path(sys.executable).resolve().parent
    home = stage.parent
    if not stage.name.startswith(".cet-update-") or not (home / "CET-Practice.exe").is_file():
        raise RuntimeError("Invalid staging directory")
    deadline = time.monotonic() + 45
    with (home / "data/instance.lock").open("r+b") as lock:
        while True:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.25)
        while True:
            try:
                swap(home, stage)
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.5)
    binary = "英语研习室.exe" if sys.argv[1:] == ["desktop"] else "CET-Practice.exe"
    subprocess.Popen([str(home / binary)], cwd=home, env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        ctypes.windll.user32.MessageBoxW(None, f"更新失败，请关闭程序后重试或从发布页下载。\n{error}", "英语研习室", 16)
        sys.exit(1)
