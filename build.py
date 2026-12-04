#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build.py — сборка DiskCleaner.exe. Используется и build_exe.bat, и GitHub Actions.

    python build.py            # PyInstaller, один .exe (по умолчанию)
    python build.py --onedir   # PyInstaller, папка с exe — реже ловит ложные срабатывания антивирусов
    python build.py --nuitka   # Nuitka: компиляция в машинный код — антивирусы ругаются реже всего,
                               # но сборка дольше и нужен компилятор C (Nuitka скачает его сам)

Результат — в dist\\, рядом файл SHA256SUMS.txt с контрольными суммами.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DIST = HERE / "dist"
WORK = HERE / "build_tmp"
NAME = "DiskCleaner"


def version() -> str:
    text = (HERE / "cleanup_c.py").read_text(encoding="utf-8")
    return re.search(r'^__version__ = "([^"]+)"', text, re.M).group(1)


def version_file(ver: str) -> Path:
    """Метаданные exe (вкладка «Подробно» в свойствах файла) из __version__."""
    nums = [int(x) for x in ver.split(".")] + [0] * 4
    tup = ", ".join(str(n) for n in nums[:4])
    WORK.mkdir(exist_ok=True)
    path = WORK / "version_info.txt"
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({tup}), prodvers=({tup}), mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'DiskCleaner contributors'),
      StringStruct('FileDescription', 'DiskCleaner - Windows junk cleaner'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', '{NAME}'),
      StringStruct('OriginalFilename', '{NAME}.exe'),
      StringStruct('ProductName', '{NAME}'),
      StringStruct('ProductVersion', '{ver}'),
      StringStruct('LegalCopyright', 'MIT License')])]),
    VarFileInfo([VarStruct('Translation', [0x0409, 1200])])
  ]
)
""", encoding="utf-8")
    return path


def run(cmd: list[str]) -> None:
    print(">", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=HERE)


def build_pyinstaller(ver: str, onedir: bool) -> Path:
    icon = HERE / "cleanup_icon.ico"
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--onedir" if onedir else "--onefile", "--windowed",
        "--noupx",                      # упакованные UPX exe антивирусы помечают чаще
        "--name", NAME,
        "--icon", str(icon),
        "--version-file", str(version_file(ver)),
        "--add-data", f"{icon};.",
        "--paths", str(HERE),
        "--hidden-import", "cleanup_c", "--hidden-import", "i18n",
        "--exclude-module", "tkinter", "--exclude-module", "unittest",
        "--exclude-module", "pydoc", "--exclude-module", "PIL", "--exclude-module", "numpy",
        "--distpath", str(DIST), "--workpath", str(WORK), "--specpath", str(WORK),
        str(HERE / "cleanup_gui.py"),
    ]
    run(cmd)
    if onedir:
        archive = shutil.make_archive(str(DIST / f"{NAME}-{ver}-portable"), "zip", DIST / NAME)
        return Path(archive)
    return DIST / f"{NAME}.exe"


def build_nuitka(ver: str) -> Path:
    cmd = [
        sys.executable, "-m", "nuitka", "--onefile", "--assume-yes-for-downloads",
        "--enable-plugin=pyqt6", "--windows-console-mode=disable",
        f"--windows-icon-from-ico={HERE / 'cleanup_icon.ico'}",
        f"--include-data-files={HERE / 'cleanup_icon.ico'}=cleanup_icon.ico",
        "--company-name=DiskCleaner contributors", f"--product-name={NAME}",
        f"--file-version={ver}", f"--product-version={ver}",
        "--file-description=DiskCleaner - Windows junk cleaner",
        f"--output-dir={WORK}", f"--output-filename={NAME}.exe",
        str(HERE / "cleanup_gui.py"),
    ]
    run(cmd)
    DIST.mkdir(exist_ok=True)
    out = DIST / f"{NAME}.exe"
    shutil.copy2(WORK / f"{NAME}.exe", out)
    return out


def write_checksums(files: list[Path]) -> Path:
    lines = []
    for f in files:
        h = hashlib.sha256(f.read_bytes()).hexdigest()
        lines.append(f"{h}  {f.name}")
    sums = DIST / "SHA256SUMS.txt"
    # LF, а не CRLF: иначе `sha256sum -c` на Linux/macOS не найдёт файл
    sums.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return sums


def main() -> int:
    # Консоль CI (и английская Windows) — cp1252: русский текст иначе роняет сборку
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Build DiskCleaner.exe")
    ap.add_argument("--onedir", action="store_true", help="папка вместо одного exe (+ zip)")
    ap.add_argument("--nuitka", action="store_true", help="собрать Nuitka вместо PyInstaller")
    ap.add_argument("--keep-temp", action="store_true", help="не удалять build_tmp")
    args = ap.parse_args()

    ver = version()
    print(f"DiskCleaner {ver}")
    out = build_nuitka(ver) if args.nuitka else build_pyinstaller(ver, args.onedir)
    sums = write_checksums([out])
    if not args.keep_temp:
        shutil.rmtree(WORK, ignore_errors=True)   # промежуточные файлы весят под гигабайт
    print(f"\nГотово: {out}\nКонтрольные суммы: {sums}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
