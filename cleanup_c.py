#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cleanup_c.py — безопасная очистка диска C: от временных и мусорных файлов.

Windows 10/11, Python 3.8+, только стандартная библиотека.

ГЛАВНОЕ ПРАВИЛО: по умолчанию скрипт работает в режиме DRY-RUN и НИЧЕГО не удаляет.
Реальное удаление включается флагом --apply и требует подтверждения с клавиатуры.

Примеры:
    python cleanup_c.py                          # сухой прогон, все категории по умолчанию
    python cleanup_c.py --categories temp,browsers
    python cleanup_c.py --days 30                # мусорные файлы старше 30 дней
    python cleanup_c.py --apply                  # реальное удаление (спросит подтверждение)
    python cleanup_c.py --path "D:\\builds\\tmp" --days 14
"""

from __future__ import annotations

import argparse
import ctypes
import os
import stat
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    from i18n import tr, set_language, current_language
except ImportError:                       # i18n.py лежит рядом; без него — русский
    def tr(text: str, **kw) -> str:
        return text.format(**kw) if kw else text

    def set_language(lang: str | None) -> str:
        return "ru"

    def current_language() -> str:
        return "ru"

# ---------------------------------------------------------------------------
# 0. Базовые проверки окружения
# ---------------------------------------------------------------------------

if os.name != "nt":
    sys.exit("Скрипт предназначен только для Windows.")


def _env_path(name: str, default: str = "") -> Path | None:
    """Достаём путь из переменной окружения; None, если её нет."""
    value = os.environ.get(name, default)
    return Path(value) if value else None


SYSTEM_DRIVE = Path(os.environ.get("SystemDrive", "C:") + "\\")
WINDIR = _env_path("SystemRoot", r"C:\Windows")
LOCALAPPDATA = _env_path("LOCALAPPDATA")
APPDATA = _env_path("APPDATA")
USERPROFILE = _env_path("USERPROFILE")
TEMP_DIR = _env_path("TEMP")
TMP_DIR = _env_path("TMP")

__version__ = "1.2.0"

CATEGORIES = ["temp", "browsers", "apps", "messengers", "recyclebin", "winupdate",
              "drivers", "crashdumps", "oldfiles", "thumbnails", "prefetch", "gpucache",
              "devcache", "downloads"]
# Prefetch по умолчанию НЕ трогаем: он ускоряет запуск программ и восстанавливается медленно.
# devcache тоже не в дефолте: пакеты восстановимы, но их придётся качать заново.
# downloads — это файлы пользователя: только по явному выбору и каждый файл вручную.
DEFAULT_CATEGORIES = ["temp", "browsers", "apps", "messengers", "recyclebin", "winupdate",
                      "drivers", "crashdumps", "oldfiles", "thumbnails", "gpucache"]
# В интерфейсе найденное в этих категориях НЕ отмечается автоматически
UNCHECKED_BY_DEFAULT = {"downloads"}
# Автоочистка по расписанию никогда не трогает эти категории
NEVER_AUTO = {"downloads", "recyclebin"}

# Стандартные кэш-папки движка Chromium (браузеры, Electron, CEF, WebView2).
# Всё это пересоздаётся автоматически; куки, логины и настройки лежат в других местах.
CHROMIUM_CACHE_DIRS = (
    "Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache",
    "DawnWebGPUCache", "GrShaderCache", "ShaderCache", "Media Cache",
    "Service Worker/CacheStorage", "Service Worker/ScriptCache",
)

# Одиночные файлы, которые разрешено удалять, хотя их папка под защитой
SAFE_SINGLE_FILES: set[str] = set()
if WINDIR:
    SAFE_SINGLE_FILES.add(os.path.normcase(str(WINDIR / "MEMORY.DMP")))

JUNK_EXTENSIONS = {".tmp", ".log", ".dmp", ".bak", ".old", ".chk", ".gid", ".etl"}


# ---------------------------------------------------------------------------
# 1. Чёрный список: что нельзя чистить ни при каких обстоятельствах
# ---------------------------------------------------------------------------

def _blacklist() -> list[Path]:
    """
    Пути, которые запрещено использовать как корень очистки и запрещено удалять.
    Проверка идёт по нормализованному (resolve) пути в нижнем регистре.
    """
    items: list[Path | None] = [
        SYSTEM_DRIVE,
        SYSTEM_DRIVE / "Users",
        SYSTEM_DRIVE / "Program Files",
        SYSTEM_DRIVE / "Program Files (x86)",
        SYSTEM_DRIVE / "ProgramData",
        SYSTEM_DRIVE / "Windows.old",          # удаляется только через «Очистку диска»
        _env_path("ProgramFiles"),
        _env_path("ProgramFiles(x86)"),
        _env_path("ProgramData"),
        WINDIR,
        WINDIR / "System32",
        WINDIR / "SysWOW64",
        WINDIR / "WinSxS",
        WINDIR / "assembly",
        WINDIR / "Boot",
        WINDIR / "Fonts",
        WINDIR / "INF",
        WINDIR / "Installer",                   # кэш MSI: удаление ломает обновление/удаление программ
        WINDIR / "System32" / "config",
        WINDIR / "System32" / "drivers",
        USERPROFILE,
        APPDATA,                                # Roaming целиком — это настройки программ
        LOCALAPPDATA,                           # только целиком; отдельные Cache-подпапки разрешены
    ]
    if USERPROFILE:
        for name in ("Desktop", "Documents", "Downloads", "Pictures", "Music",
                     "Videos", "OneDrive", "Favorites", "Saved Games", "Links"):
            items.append(USERPROFILE / name)
    if LOCALAPPDATA:
        items.append(LOCALAPPDATA / "Programs")

    out: list[Path] = []
    for p in items:
        if p is None:
            continue
        try:
            out.append(Path(os.path.normcase(os.path.normpath(str(p)))))
        except OSError:
            continue
    return out


BLACKLIST = _blacklist()


def _norm(p: Path) -> Path:
    """Нормализованный путь для сравнений (регистр + слэши + .. )."""
    return Path(os.path.normcase(os.path.abspath(str(p))))


def is_blacklisted(path: Path) -> bool:
    """True, если путь совпадает с элементом чёрного списка."""
    return _norm(path) in BLACKLIST


def is_valid_root(path: Path) -> tuple[bool, str]:
    """
    Можно ли использовать папку как корень очистки?
    Запрещаем: корень диска, элементы чёрного списка и любую папку,
    которая является родителем защищённой папки (иначе снесём её содержимое).
    """
    n = _norm(path)
    if n.parent == n:
        return False, tr("корень диска")
    if n in BLACKLIST:
        return False, tr("в чёрном списке")
    for b in BLACKLIST:
        # n является предком защищённого пути -> чистить внутри нельзя
        if b != n and str(b).startswith(str(n) + os.sep):
            return False, tr("содержит защищённый путь {path}", path=b)
    return True, ""


def is_inside(child: Path, parent: Path) -> bool:
    """Строго внутри (не равно самому parent)."""
    c, p = str(_norm(child)), str(_norm(parent))
    return c.startswith(p + os.sep)


# ---------------------------------------------------------------------------
# 2. Утилиты файловой системы
# ---------------------------------------------------------------------------

def long_path(p: Path | str) -> str:
    """
    Префикс \\\\?\\ для путей длиннее 240 символов — иначе Windows не даст их удалить.
    """
    s = str(p)
    if len(s) > 240 and not s.startswith("\\\\?\\"):
        return "\\\\?\\" + s
    return s


def is_reparse_point(path: Path) -> bool:
    """
    Symlink или junction. Такие объекты НИКОГДА не разворачиваем: иначе можно
    случайно уйти за пределы разрешённой папки и удалить что-то чужое.
    """
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def human(size: float) -> str:
    """Байты -> человекочитаемый вид."""
    units = (("Б", "КБ", "МБ", "ГБ", "ТБ", "ПБ") if current_language() == "ru"
             else ("B", "KB", "MB", "GB", "TB", "PB"))
    for unit in units[:-1]:
        if abs(size) < 1024.0:
            return f"{size:,.1f} {unit}".replace(",", " ")
        size /= 1024.0
    return f"{size:.1f} {units[-1]}"


def tree_info(path: Path) -> tuple[int, int, float]:
    """
    Один проход по дереву: (размер, число файлов, самое свежее время изменения).
    Symlink/junction не разворачиваются, ошибки доступа тихо пропускаются.
    Для файла — его собственные значения.
    """
    try:
        st = os.lstat(path)
    except OSError:
        return 0, 0, 0.0
    newest = st.st_mtime
    is_link = bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    if not stat.S_ISDIR(st.st_mode) or is_link:
        return st.st_size, 1, newest
    total = files = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        est = entry.stat(follow_symlinks=False)
                        if est.st_mtime > newest:
                            newest = est.st_mtime
                        if entry.is_dir(follow_symlinks=False):
                            attrs = getattr(est, "st_file_attributes", 0)
                            if not attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                                stack.append(Path(entry.path))
                        else:
                            total += est.st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files, newest


def scan_tree(path: Path) -> tuple[int, int]:
    """Размер и количество файлов внутри path."""
    size, files, _ = tree_info(path)
    return size, files


def entry_size(path: Path) -> tuple[int, int]:
    """Размер элемента: файл — свой размер, папка — рекурсивно."""
    size, files, _ = tree_info(path)
    return size, files


def older_than(path: Path, days: float) -> bool:
    """Файл не изменялся дольше N дней (0 — фильтр отключён)."""
    if days <= 0:
        return True
    try:
        return (time.time() - os.lstat(path).st_mtime) > days * 86400
    except OSError:
        return False


def newest_mtime(path: Path) -> float:
    """Самое свежее время изменения внутри дерева — чтобы не удалять «живые» папки."""
    return tree_info(path)[2]


# ---------------------------------------------------------------------------
# 3. Модель цели очистки
# ---------------------------------------------------------------------------

class Target:
    """Один объект к удалению: файл или папка (вместе с содержимым)."""

    __slots__ = ("path", "category", "size", "files", "note")

    def __init__(self, path: Path, category: str, note: str = "",
                 stats: tuple[int, int] | None = None):
        self.path = path
        self.category = category
        self.note = note
        # stats передаётся, если размер уже посчитан (экономит второй обход дерева)
        self.size, self.files = stats if stats is not None else entry_size(path)

    def __repr__(self) -> str:
        return f"<Target {self.category} {self.path} {human(self.size)}>"


class ScanCancelled(Exception):
    """Пользователь нажал «Отмена» во время сканирования."""


class Collector:
    """
    Собирает цели и следит за безопасностью:
    каждый кандидат обязан лежать СТРОГО ВНУТРИ одного из зарегистрированных корней
    (или быть файлом прямо в «файловом» корне, см. add_file_root).
    """

    def __init__(self, verbose: bool = False, exclusions: list | None = None,
                 cancel_event=None):
        self.roots: list[Path] = []
        self.file_roots: set[str] = set()
        self.targets: list[Target] = []
        self.skipped: list[str] = []
        self.excluded = 0
        self.verbose = verbose
        self.exclusions = [str(_norm(Path(p))) for p in (exclusions or []) if str(p).strip()]
        self.cancel_event = cancel_event
        self._seen: set[str] = set()

    # -- служебное -----------------------------------------------------------

    def check_cancel(self) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise ScanCancelled()

    def skip(self, message: str) -> None:
        if message not in self.skipped:
            self.skipped.append(message)

    def is_excluded(self, path: Path) -> bool:
        """Путь совпадает с исключением пользователя или лежит внутри него."""
        n = str(_norm(path))
        return any(n == e or n.startswith(e + os.sep) for e in self.exclusions)

    # -- корни ---------------------------------------------------------------

    def add_root(self, path: Path) -> bool:
        """Регистрирует папку как разрешённый корень очистки."""
        try:
            if not path or not path.exists():
                return False
        except OSError:
            return False
        if self.is_excluded(path):
            self.excluded += 1
            return False
        ok, reason = is_valid_root(path)
        if not ok:
            self.skip(tr("КОРЕНЬ ОТКЛОНЁН: {path} ({reason})", path=path, reason=reason))
            return False
        if is_reparse_point(path):
            self.skip(tr("КОРЕНЬ ОТКЛОНЁН: {path} ({reason})", path=path,
                         reason="symlink/junction"))
            return False
        n = _norm(path)
        if n not in [_norm(r) for r in self.roots]:
            self.roots.append(path)
        return True

    def add_file_root(self, path: Path) -> bool:
        """
        Папка, из которой можно удалять ТОЛЬКО файлы, лежащие прямо в ней
        (без подпапок). Нужна для «Загрузок»: сама папка под защитой, но старые
        установщики в ней — законная цель. Корень диска и Windows запрещены.
        """
        try:
            if not path or not path.is_dir() or is_reparse_point(path):
                return False
        except OSError:
            return False
        n = _norm(path)
        if n.parent == n or (WINDIR and (n == _norm(WINDIR) or is_inside(n, WINDIR))):
            return False
        if self.is_excluded(path):
            self.excluded += 1
            return False
        self.file_roots.add(str(n))
        return True

    def _allowed(self, path: Path) -> bool:
        """Кандидат внутри разрешённого корня и не в чёрном списке."""
        if is_blacklisted(path):
            return False
        if any(is_inside(path, root) for root in self.roots):
            return True
        n = _norm(path)
        try:
            return str(n.parent) in self.file_roots and path.is_file() \
                and not is_reparse_point(path)
        except OSError:
            return False

    # -- цели ----------------------------------------------------------------

    def add(self, path: Path, category: str, note: str = "",
            stats: tuple[int, int] | None = None) -> None:
        self.check_cancel()
        key = str(_norm(path))
        if key in self._seen:
            return
        try:
            if not path.exists() and not path.is_symlink():
                return
        except OSError:
            return
        if self.is_excluded(path):
            self.excluded += 1
            return
        if not self._allowed(path):
            self.skip(tr("ЗАБЛОКИРОВАНО: {path}", path=path))
            return
        if is_reparse_point(path):
            self.skip(tr("ПРОПУСК symlink/junction: {path}", path=path))
            return
        self._seen.add(key)
        target = Target(path, category, note, stats)
        if target.size == 0 and target.files == 0:
            return  # пустышка — нечего показывать в отчёте
        self.targets.append(target)

    def add_known_file(self, path: Path, category: str, note: str = "") -> None:
        """
        Файл из белого списка SAFE_SINGLE_FILES (например, C:\\Windows\\MEMORY.DMP):
        его папка защищена целиком, поэтому обычная проверка корня не подходит.
        """
        key = os.path.normcase(os.path.abspath(str(path)))
        if key not in SAFE_SINGLE_FILES or key in self._seen or self.is_excluded(path):
            return
        try:
            if not path.is_file() or is_reparse_point(path):
                return
        except OSError:
            return
        self._seen.add(key)
        target = Target(path, category, note)
        if target.size:
            self.targets.append(target)


# ---------------------------------------------------------------------------
# 4. Сборщики по категориям
# ---------------------------------------------------------------------------

def _add_if_old(c: Collector, p: Path, category: str, min_days: float,
                note: str = "") -> None:
    """
    Добавляет объект, если внутри него ничего не менялось min_days дней
    («свежие» временные файлы могут использоваться прямо сейчас).
    Размер и возраст считаются за один проход по дереву.
    """
    c.check_cancel()
    size, files, newest = tree_info(p)
    if min_days > 0 and newest > time.time() - min_days * 86400:
        return
    c.add(p, category, note, stats=(size, files))


def collect_temp(c: Collector, min_days: float) -> None:
    """%TEMP%, %TMP%, C:\\Windows\\Temp — удаляем содержимое, но не сами папки."""
    for root in filter(None, (TEMP_DIR, TMP_DIR, WINDIR / "Temp" if WINDIR else None)):
        if not c.add_root(root):
            continue
        for entry in _safe_scandir(c, root):
            _add_if_old(c, Path(entry.path), "temp", min_days)

    # Временные папки приложений из Microsoft Store (UWP): TempState и AC\Temp
    packages = LOCALAPPDATA / "Packages" if LOCALAPPDATA else None
    if packages and packages.is_dir():
        for pkg in _safe_scandir(c, packages):
            for rel in ("TempState", "AC/Temp", "AC/INetCache"):
                folder = Path(pkg.path).joinpath(*rel.split("/"))
                try:
                    if not folder.is_dir() or is_reparse_point(folder):
                        continue
                except OSError:
                    continue
                if not c.add_root(folder):
                    continue
                for entry in _safe_scandir(c, folder):
                    _add_if_old(c, Path(entry.path), "temp", min_days,
                                pkg.name.split("_")[0])


def _profile_caches(c: Collector, profile: Path, category: str, label: str) -> int:
    """
    Чистит стандартные кэш-подпапки Chromium внутри одного профиля/приложения.
    Удаляется только СОДЕРЖИМОЕ кэш-папок, сами папки остаются.
    Возвращает число найденных кэш-папок.
    """
    found = 0
    for sub in CHROMIUM_CACHE_DIRS:
        cache_dir = profile.joinpath(*sub.split("/"))
        try:
            if not cache_dir.is_dir() or is_reparse_point(cache_dir):
                continue
        except OSError:
            continue
        if not c.add_root(cache_dir):
            continue
        found += 1
        for entry in _safe_scandir(c, cache_dir):
            c.add(Path(entry.path), category, label)
    return found


def _chromium_caches(c: Collector, user_data: Path, label: str) -> None:
    """Кэш-папки Chromium-браузеров: перебираем профили внутри User Data."""
    if not user_data.is_dir():
        return
    try:
        profiles = [p for p in user_data.iterdir() if p.is_dir()]
    except OSError:
        return
    for profile in profiles:
        if profile.name != "Default" and not profile.name.startswith(("Profile ", "Guest", "System Profile")):
            continue
        _profile_caches(c, profile, "browsers", label)
    # общий шейдерный кэш браузера (вне профилей)
    _profile_caches(c, user_data, "browsers", label)
    for sub in ("ShaderCache/GPUCache", "GrShaderCache/GPUCache"):
        shader = user_data.parent.joinpath(*sub.split("/"))
        if shader.is_dir() and c.add_root(shader):
            for entry in _safe_scandir(c, shader):
                c.add(Path(entry.path), "browsers", label)


def _safe_scandir(c: Collector, path: Path) -> list[os.DirEntry]:
    c.check_cancel()
    try:
        return list(os.scandir(path))
    except OSError as e:
        c.skip(tr("НЕТ ДОСТУПА: {path} ({reason})", path=path, reason=e.strerror))
        return []


CHROMIUM_BROWSERS = [
    ("Google/Chrome/User Data", "Chrome"),
    ("Google/Chrome Beta/User Data", "Chrome Beta"),
    ("Google/Chrome SxS/User Data", "Chrome Canary"),
    ("Microsoft/Edge/User Data", "Edge"),
    ("Microsoft/Edge Beta/User Data", "Edge Beta"),
    ("Microsoft/Edge Dev/User Data", "Edge Dev"),
    ("BraveSoftware/Brave-Browser/User Data", "Brave"),
    ("Yandex/YandexBrowser/User Data", "Yandex"),
    ("Vivaldi/User Data", "Vivaldi"),
    ("Chromium/User Data", "Chromium"),
    ("Thorium/User Data", "Thorium"),
    ("CentBrowser/User Data", "Cent"),
    ("Comodo/Dragon/User Data", "Comodo Dragon"),
    ("Epic Privacy Browser/User Data", "Epic"),
    ("Coccoc/Browser/User Data", "CocCoc"),
]


def collect_browsers(c: Collector) -> None:
    """Кэш браузеров. Cookies, пароли, история и закладки НЕ трогаются."""
    if LOCALAPPDATA:
        for rel, label in CHROMIUM_BROWSERS:
            _chromium_caches(c, LOCALAPPDATA.joinpath(*rel.split("/")), label)

        # Opera хранит профиль прямо в папке «Opera Stable», без User Data/Default
        for name, label in (("Opera Stable", "Opera"), ("Opera GX Stable", "Opera GX")):
            for base in filter(None, (LOCALAPPDATA, APPDATA)):
                profile = base / "Opera Software" / name
                if profile.is_dir():
                    _profile_caches(c, profile, "browsers", label)

        # Кэш IE/WebView/Office — то же, что «Временные файлы Интернета» в cleanmgr
        inet = LOCALAPPDATA / "Microsoft" / "Windows" / "INetCache"
        if inet.is_dir() and c.add_root(inet):
            for entry in _safe_scandir(c, inet):
                c.add(Path(entry.path), "browsers", "INetCache")

        # Firefox и его форки: кэш в Local, startupCache в Roaming
        for vendor, label in GECKO_BROWSERS:
            local = LOCALAPPDATA.joinpath(*vendor.split("/"), "Profiles")
            if local.is_dir():
                for profile in _safe_scandir(c, local):
                    for sub in ("cache2", "startupCache", "thumbnails", "jumpListCache"):
                        cache = Path(profile.path) / sub
                        if cache.is_dir() and c.add_root(cache):
                            for entry in _safe_scandir(c, cache):
                                c.add(Path(entry.path), "browsers", label)

    if APPDATA:
        for vendor, label in GECKO_BROWSERS:
            roaming = APPDATA.joinpath(*vendor.split("/"), "Profiles")
            if roaming.is_dir():
                for profile in _safe_scandir(c, roaming):
                    startup = Path(profile.path) / "startupCache"
                    if startup.is_dir() and c.add_root(startup):
                        for entry in _safe_scandir(c, startup):
                            c.add(Path(entry.path), "browsers", label)


GECKO_BROWSERS = [
    ("Mozilla/Firefox", "Firefox"),
    ("Waterfox", "Waterfox"),
    ("LibreWolf", "LibreWolf"),
    ("Mozilla/SeaMonkey", "SeaMonkey"),
    ("Thunderbird", "Thunderbird"),
    ("Zen", "Zen"),
    ("Floorp", "Floorp"),
]


# ---------------------------------------------------------------------------
# 4b. Кэши программ (Electron/CEF/WebView2 и известные приложения)
# ---------------------------------------------------------------------------

# Папки, которые не трогаем при автопоиске: это браузеры (у них свой сборщик)
# или данные, где «Cache» может оказаться не кэшем.
APP_SCAN_EXCLUDE = {
    "google", "microsoft\\edge", "bravesoftware", "yandex", "vivaldi", "chromium",
    "mozilla", "opera software", "packages", "temp", "programs", "nvidia", "amd",
    "intel", "d3dscache", "crashdumps", "pip", "uv", "npm-cache", "yarn", "pnpm-store",
    "nuget", "docker", "thorium", "centbrowser", "comodo", "coccoc",
}

# Кэши конкретных программ, которые не похожи на Chromium-раскладку.
# (база, относительный путь, подпись)
KNOWN_APP_CACHES: list[tuple[str, str, str]] = [
    ("local", "Spotify/Data", "Spotify"),
    ("local", "Spotify/Browser/Cache", "Spotify"),
    ("local", "Steam/htmlcache", "Steam"),
    ("local", "EpicGamesLauncher/Saved/webcache", "Epic Games"),
    ("local", "EpicGamesLauncher/Saved/webcache_4147", "Epic Games"),
    ("local", "EpicGamesLauncher/Saved/webcache_4430", "Epic Games"),
    ("local", "EpicGamesLauncher/Saved/Logs", "Epic Games"),
    ("local", "Battle.net/BrowserCaches", "Battle.net"),
    ("local", "Battle.net/Cache", "Battle.net"),
    ("local", "Origin/ThinSetup", "Origin"),
    ("local", "Microsoft/Terminal Server Client/Cache", "Remote Desktop"),
    ("local", "Adobe/AcroCef/DC/Acrobat/Cache", "Adobe Acrobat"),
    ("roaming", "Adobe/Common/Media Cache Files", "Adobe Media Cache"),
    ("roaming", "Adobe/Common/Media Cache", "Adobe Media Cache"),
    ("roaming", "Code/CachedData", "VS Code"),
    ("roaming", "Code/CachedExtensionVSIXs", "VS Code"),
    ("roaming", "Code/logs", "VS Code"),
    ("roaming", "Code - Insiders/CachedData", "VS Code Insiders"),
    ("roaming", "Cursor/CachedData", "Cursor"),
    ("roaming", "Cursor/logs", "Cursor"),
    ("roaming", "Zoom/logs", "Zoom"),
]


def _iter_app_dirs(base: Path, depth: int = 2):
    """Папки программ в AppData: Vendor и Vendor\\App (без reparse point'ов)."""
    level = [base]
    for _ in range(depth):
        nxt = []
        for folder in level:
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for entry in entries:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                p = Path(entry.path)
                rel = os.path.normcase(os.path.relpath(str(p), str(base)))
                if rel in APP_SCAN_EXCLUDE or rel.split(os.sep)[0] in APP_SCAN_EXCLUDE:
                    continue
                if is_reparse_point(p):
                    continue
                yield p
                nxt.append(p)
        level = nxt


def _looks_like_chromium_app(folder: Path) -> bool:
    """
    Признак Electron/CEF-приложения: рядом лежат «Code Cache» или «GPUCache».
    Одной папки «Cache» мало — у других программ это может быть что угодно.
    """
    return (folder / "Code Cache").is_dir() or (folder / "GPUCache").is_dir()


def collect_apps(c: Collector) -> None:
    """
    Кэши программ: Discord, Slack, Teams, VS Code, Spotify, Steam, Epic, Zoom и
    любые другие Electron/CEF-приложения, найденные автоматически по раскладке
    кэш-папок. Удаляется только содержимое кэшей: настройки, логины и
    переписка лежат в других папках и не затрагиваются.
    """
    for base in filter(None, (APPDATA, LOCALAPPDATA)):
        if not base.is_dir():
            continue
        for folder in _iter_app_dirs(base):
            label = os.path.relpath(str(folder), str(base)).replace(os.sep, " / ")
            if _looks_like_chromium_app(folder):
                _profile_caches(c, folder, "apps", label)
            # WebView2 внутри приложения: <App>\EBWebView\Default
            for webview in ("EBWebView/Default", "WebView2/Default"):
                wv = folder.joinpath(*webview.split("/"))
                try:
                    if wv.is_dir() and not is_reparse_point(wv):
                        _profile_caches(c, wv, "apps", label)
                except OSError:
                    continue

    for where, rel, label in KNOWN_APP_CACHES:
        base = LOCALAPPDATA if where == "local" else APPDATA
        if not base:
            continue
        folder = base.joinpath(*rel.split("/"))
        try:
            if not folder.is_dir():
                continue
        except OSError:
            continue
        if not c.add_root(folder):
            continue
        for entry in _safe_scandir(c, folder):
            c.add(Path(entry.path), "apps", label)


# ---------------------------------------------------------------------------
# 4c. Дампы падений и отчёты об ошибках
# ---------------------------------------------------------------------------

def collect_crashdumps(c: Collector) -> None:
    """
    Дампы памяти и отчёты Windows Error Reporting. Нужны только для отладки
    падений; MEMORY.DMP и LiveKernelReports бывают по несколько гигабайт.
    """
    roots: list[tuple[Path, str]] = []
    if WINDIR:
        roots += [(WINDIR / "Minidump", "Minidump"),
                  (WINDIR / "LiveKernelReports", "LiveKernelReports")]
        c.add_known_file(WINDIR / "MEMORY.DMP", "crashdumps", tr("полный дамп памяти"))
    program_data = _env_path("ProgramData")
    if program_data:
        wer = program_data / "Microsoft" / "Windows" / "WER"
        roots += [(wer / "ReportArchive", "WER"), (wer / "ReportQueue", "WER"),
                  (wer / "Temp", "WER")]
    if LOCALAPPDATA:
        roots.append((LOCALAPPDATA / "CrashDumps", "CrashDumps"))
        wer = LOCALAPPDATA / "Microsoft" / "Windows" / "WER"
        roots += [(wer / "ReportArchive", "WER"), (wer / "ReportQueue", "WER")]
        # дампы крупных программ, которые складывают их к себе
        roots.append((LOCALAPPDATA / "Steam" / "dumps", "Steam"))

    for root, label in roots:
        try:
            if not root.is_dir():
                continue
        except OSError:
            continue
        if not c.add_root(root):
            continue
        for entry in _safe_scandir(c, root):
            c.add(Path(entry.path), "crashdumps", label)


def collect_winupdate(c: Collector, days: float) -> None:
    """Кэш скачанных обновлений и логи Windows Update / CBS."""
    if not WINDIR:
        return
    sd_download = WINDIR / "SoftwareDistribution" / "Download"
    if sd_download.is_dir() and c.add_root(sd_download):
        for entry in _safe_scandir(c, sd_download):
            # свежие пакеты могут быть нужны текущему обновлению
            _add_if_old(c, Path(entry.path), "winupdate", max(days, 1), "SoftwareDistribution")

    # Кэш оптимизации доставки: Windows раздаёт обновления другим ПК и хранит их тут
    for do_cache in (
        WINDIR / "ServiceProfiles" / "NetworkService" / "AppData" / "Local" / "Microsoft"
        / "Windows" / "DeliveryOptimization" / "Cache",
        WINDIR / "SoftwareDistribution" / "DeliveryOptimization",
    ):
        try:
            if not do_cache.is_dir() or not c.add_root(do_cache):
                continue
        except OSError:
            continue  # без прав администратора папка недоступна
        for entry in _safe_scandir(c, do_cache):
            p = Path(entry.path)
            if older_than(p, max(days, 1)):
                c.add(p, "winupdate", "Delivery Optimization")

    # ВНИМАНИЕ: SoftwareDistribution\DataStore\Logs сюда намеренно НЕ включён —
    # там лежат edb*.jrs/edb.log работающей ESE-базы Windows Update. Их можно трогать
    # только при остановленной службе wuauserv, а выигрыш — единицы мегабайт.
    for rel in ("Logs/WindowsUpdate", "Logs/CBS",
                "Logs/DISM", "Logs/MoSetup", "Logs/SIH"):
        log_dir = WINDIR.joinpath(*rel.split("/"))
        if log_dir.is_dir() and c.add_root(log_dir):
            for entry in _safe_scandir(c, log_dir):
                p = Path(entry.path)
                if p.is_file() and older_than(p, days):
                    c.add(p, "winupdate", rel)


def collect_thumbnails(c: Collector) -> None:
    """thumbcache_*.db и iconcache_*.db — Windows пересоздаст их сам."""
    if not LOCALAPPDATA:
        return
    explorer = LOCALAPPDATA / "Microsoft" / "Windows" / "Explorer"
    if not explorer.is_dir() or not c.add_root(explorer):
        return
    for entry in _safe_scandir(c, explorer):
        name = entry.name.lower()
        if entry.is_file() and (name.startswith("thumbcache_") or name.startswith("iconcache_")):
            c.add(Path(entry.path), "thumbnails")


def collect_prefetch(c: Collector, days: float) -> None:
    """C:\\Windows\\Prefetch — только по явному запросу пользователя."""
    if not WINDIR:
        return
    prefetch = WINDIR / "Prefetch"
    if not prefetch.is_dir() or not c.add_root(prefetch):
        return
    for entry in _safe_scandir(c, prefetch):
        p = Path(entry.path)
        if p.is_file() and p.suffix.lower() == ".pf" and older_than(p, days):
            c.add(p, "prefetch")


def collect_gpucache(c: Collector) -> None:
    """
    Кэш скомпилированных шейдеров: NVIDIA DXCache/GLCache/ComputeCache, D3DSCache, AMD/Intel.
    Драйверы его не чистят, он может разрастись до десятков ГБ. Пересоздаётся сам.
    """
    if not LOCALAPPDATA:
        return
    candidates = [
        LOCALAPPDATA / "NVIDIA" / "DXCache",
        LOCALAPPDATA / "NVIDIA" / "GLCache",
        LOCALAPPDATA / "NVIDIA" / "ComputeCache",
        LOCALAPPDATA / "NVIDIA" / "OptixCache",
        LOCALAPPDATA / "D3DSCache",
        LOCALAPPDATA / "AMD" / "DxCache",
        LOCALAPPDATA / "AMD" / "DxcCache",
        LOCALAPPDATA / "AMD" / "GLCache",
        LOCALAPPDATA / "Intel" / "ShaderCache",
    ]
    for cache_dir in candidates:
        if not cache_dir.is_dir() or not c.add_root(cache_dir):
            continue
        for entry in _safe_scandir(c, cache_dir):
            c.add(Path(entry.path), "gpucache", cache_dir.name)


def collect_devcache(c: Collector) -> None:
    """
    Кэши пакетных менеджеров. Всё восстановимо, но требует повторной закачки —
    поэтому категория не входит в набор по умолчанию.
    """
    home = USERPROFILE
    entries: list[tuple[Path | None, str]] = []
    if LOCALAPPDATA:
        entries += [
            (LOCALAPPDATA / "pip" / "cache", "pip"),
            (LOCALAPPDATA / "uv" / "cache", "uv"),
            (LOCALAPPDATA / "npm-cache", "npm"),
            (LOCALAPPDATA / "Yarn" / "Cache", "yarn"),
            (LOCALAPPDATA / "pnpm-store", "pnpm"),
            (LOCALAPPDATA / "NuGet" / "v3-cache", "nuget"),
            (LOCALAPPDATA / "NuGet" / "http-cache", "nuget"),
            (LOCALAPPDATA / "NuGet" / "plugins-cache", "nuget"),
            (LOCALAPPDATA / "Yarn" / "Berry" / "cache", "yarn"),
            (LOCALAPPDATA / "pnpm" / "store", "pnpm"),
            (LOCALAPPDATA / "go-build", "go"),
            (LOCALAPPDATA / "Composer", "composer"),
            (LOCALAPPDATA / "deno", "deno"),
            (LOCALAPPDATA / "electron" / "Cache", "electron"),
            (LOCALAPPDATA / "electron-builder" / "Cache", "electron-builder"),
            (LOCALAPPDATA / "node-gyp" / "Cache", "node-gyp"),
        ]
    if home:
        entries += [
            (home / ".cargo" / "registry" / "cache", "cargo"),
            (home / ".cargo" / "registry" / "src", "cargo"),
            (home / ".gradle" / "caches" / "modules-2", "gradle"),
            (home / ".gradle" / "caches" / "build-cache-1", "gradle"),
            (home / "go" / "pkg" / "mod" / "cache" / "download", "go"),
            (home / ".cache" / "pip", "pip"),
            (home / ".cache" / "puppeteer", "puppeteer"),
            (home / ".bun" / "install" / "cache", "bun"),
            (home / ".gradle" / "wrapper" / "dists", "gradle"),
            (home / ".gradle" / "daemon", "gradle"),
            (home / ".nuget" / "packages", "nuget"),
            (home / ".m2" / "repository", "maven"),
        ]
    for path, label in entries:
        if not path or not path.is_dir() or not c.add_root(path):
            continue
        for entry in _safe_scandir(c, path):
            c.add(Path(entry.path), "devcache", label)


def collect_old_junk(c: Collector, roots: list[Path], days: float,
                     extensions: set[str], any_extension: bool = False) -> None:
    """Файлы с «мусорными» расширениями старше N дней внутри указанных корней."""
    for root in roots:
        if not root or not root.is_dir():
            continue
        if not c.add_root(root):
            continue
        stack = [root]
        while stack:
            current = stack.pop()
            for entry in _safe_scandir(c, current):
                p = Path(entry.path)
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if not is_reparse_point(p) and not is_blacklisted(p):
                            stack.append(p)
                        continue
                except OSError:
                    continue
                if not any_extension and p.suffix.lower() not in extensions:
                    continue
                if older_than(p, days):
                    c.add(p, "oldfiles", p.suffix.lower() or tr("файл"))


def default_junk_roots() -> list[Path]:
    """
    Где ищем .tmp/.log/.dmp/.bak по умолчанию.
    Специально НЕ сканируем весь диск — только заведомо временные области.
    """
    roots: list[Path] = []
    if WINDIR:
        roots += [WINDIR / "Temp", WINDIR / "Logs", WINDIR / "Panther",
                  WINDIR / "System32" / "LogFiles" / "setupcln",
                  WINDIR / "Debug", WINDIR / "security" / "logs"]
    if LOCALAPPDATA:
        roots += [LOCALAPPDATA / "Temp"]
    if TEMP_DIR:
        roots.append(TEMP_DIR)
    return [r for r in roots if r and r.is_dir()]


# ---------------------------------------------------------------------------
# 4c'. Telegram и его форки (AyuGram, 64Gram, Kotatogram…)
# ---------------------------------------------------------------------------

TELEGRAM_EXES = {"telegram.exe", "ayugram.exe", "64gram.exe", "kotatogram.exe",
                 "materialgram.exe", "forkgram.exe", "telegramdesktop.exe"}


def _telegram_data_dirs() -> list[tuple[Path, Path]]:
    """
    Папки Telegram Desktop и форков: (папка программы, tdata).
    Признак — файл tdata\\key_datas. Ищем в AppData и у портативных сборок:
    Загрузки, Рабочий стол, Документы, корни дисков.
    """
    bases: list[Path] = []
    if APPDATA:
        bases.append(APPDATA)
    if USERPROFILE:
        bases += [USERPROFILE / n for n in ("Downloads", "Desktop", "Documents")]
    downloads = downloads_folder()
    if downloads:
        bases.append(downloads)
    if LOCALAPPDATA:
        bases.append(LOCALAPPDATA / "Programs")
    bases += [Path(d) for d in _local_drives()]

    found: list[tuple[Path, Path]] = []
    seen: set[str] = set()
    for base in bases:
        try:
            entries = list(os.scandir(base))
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                tdata = Path(entry.path) / "tdata"
                if not (tdata / "key_datas").is_file():
                    continue
            except OSError:
                continue
            key = os.path.normcase(str(tdata))
            if key not in seen and not is_reparse_point(tdata):
                seen.add(key)
                found.append((Path(entry.path), tdata))
    return found


def collect_messengers(c: Collector) -> None:
    """
    Кэш медиа Telegram Desktop и форков: tdata\\user_data*\\cache и media_cache.
    Это то же, что кнопка «Очистить кэш» в настройках Telegram: фото и видео
    заново скачаются при открытии чата. Переписка, аккаунты и настройки не
    трогаются. Если программа запущена — пропускаем её целиком.
    """
    running = running_process_names() & TELEGRAM_EXES
    for app_dir, tdata in _telegram_data_dirs():
        try:
            exes = {f.lower() for f in os.listdir(app_dir) if f.lower().endswith(".exe")}
        except OSError:
            exes = set()
        own = exes & TELEGRAM_EXES
        # exe лежит рядом — сверяем именно его; иначе осторожничаем: любой запущенный
        # Telegram-подобный процесс может держать эту папку
        if (own & running) or (not own and running):
            c.skip(tr("ПРОПУСК: {name} запущен — закройте его, чтобы почистить кэш",
                      name=app_dir.name))
            continue
        label = app_dir.name
        folders = [tdata / "dumps"]
        try:
            for ud in tdata.iterdir():
                if ud.is_dir() and ud.name.startswith("user_data"):
                    folders += [ud / "cache", ud / "media_cache"]
        except OSError:
            pass
        for folder in folders:
            try:
                if not folder.is_dir() or not c.add_root(folder):
                    continue
            except OSError:
                continue
            for entry in _safe_scandir(c, folder):
                c.add(Path(entry.path), "messengers", label)


# ---------------------------------------------------------------------------
# 4c''. «Загрузки», остатки драйверов, Steam
# ---------------------------------------------------------------------------

DOWNLOAD_JUNK_EXTENSIONS = {".exe", ".msi", ".msix", ".msixbundle", ".appx", ".appxbundle",
                            ".zip", ".7z", ".rar", ".iso", ".img", ".torrent"}


def downloads_folder() -> Path | None:
    """Настоящая папка «Загрузки» (её могли перенести на другой диск)."""
    try:
        import uuid

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                        ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

        guid = GUID.from_buffer_copy(uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le)
        ptr = ctypes.c_void_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None,
                                                      ctypes.byref(ptr)) == 0:
            path = ctypes.wstring_at(ptr.value)
            ctypes.windll.ole32.CoTaskMemFree(ptr)
            if path:
                return Path(path)
    except Exception:  # noqa: BLE001 — запасной вариант ниже
        pass
    return USERPROFILE / "Downloads" if USERPROFILE else None


def collect_downloads(c: Collector, days: float) -> None:
    """
    Установщики, архивы и образы в «Загрузках» старше N дней — только файлы,
    лежащие прямо в папке. Подпапки не трогаются. В интерфейсе ничего не
    отмечается автоматически: пользователь выбирает сам.
    """
    folder = downloads_folder()
    if not folder or not c.add_file_root(folder):
        return
    for entry in _safe_scandir(c, folder):
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
        except OSError:
            continue
        p = Path(entry.path)
        if p.suffix.lower() in DOWNLOAD_JUNK_EXTENSIONS and older_than(p, days):
            c.add(p, "downloads", p.suffix.lower())


def collect_drivers(c: Collector) -> None:
    """
    C:\\NVIDIA и C:\\AMD — сюда установщики драйверов распаковывают себя.
    После установки эти файлы не нужны (при переустановке скачаются заново).
    """
    for name in ("NVIDIA", "AMD"):
        folder = SYSTEM_DRIVE / name
        try:
            if not folder.is_dir() or not c.add_root(folder):
                continue
        except OSError:
            continue
        for entry in _safe_scandir(c, folder):
            c.add(Path(entry.path), "drivers", tr("распакованный установщик драйвера"))


def steam_libraries() -> list[Path]:
    """Все библиотеки Steam (на любых дисках) из реестра и libraryfolders.vdf."""
    import re
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except OSError:
        return []
    libs = [steam]
    vdf = steam / "steamapps" / "libraryfolders.vdf"
    try:
        text = vdf.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'"path"\s+"([^"]+)"', text):
            libs.append(Path(m.group(1).replace("\\\\", "\\")))
    except OSError:
        pass
    out: list[Path] = []
    for lib in libs:
        if _norm(lib) not in [_norm(x) for x in out]:
            out.append(lib)
    return out


def collect_steam_shaders(c: Collector) -> None:
    """steamapps\\shadercache в каждой библиотеке Steam — Steam пересоберёт сам."""
    for lib in steam_libraries():
        folder = lib / "steamapps" / "shadercache"
        try:
            if not folder.is_dir() or not c.add_root(folder):
                continue
        except OSError:
            continue
        for entry in _safe_scandir(c, folder):
            c.add(Path(entry.path), "gpucache", "Steam shadercache")


# ---------------------------------------------------------------------------
# 4d. Единый запуск сборщиков (используется и CLI, и GUI)
# ---------------------------------------------------------------------------

COLLECTOR_STEPS: list[tuple[str, str]] = [
    ("temp", "Временные файлы Windows…"),
    ("browsers", "Кэш браузеров…"),
    ("apps", "Кэш программ…"),
    ("messengers", "Кэш Telegram…"),
    ("winupdate", "Windows Update…"),
    ("drivers", "Остатки драйверов…"),
    ("crashdumps", "Дампы падений…"),
    ("thumbnails", "Кэш миниатюр…"),
    ("gpucache", "Кэш шейдеров…"),
    ("devcache", "Кэши пакетных менеджеров…"),
    ("prefetch", "Prefetch…"),
    ("oldfiles", "Старые .tmp/.log/.dmp/.bak…"),
    ("downloads", "Старые установщики в «Загрузках»…"),
]


def run_collectors(c: Collector, categories: list[str], days: float, temp_days: float,
                   extensions: set[str] | None = None, status=None,
                   downloads_days: float = 30) -> None:
    """
    Запускает сборщики выбранных категорий; status(label) — для прогресса.
    При отмене (c.cancel_event) бросает ScanCancelled.
    """
    extensions = extensions or JUNK_EXTENSIONS
    actions = {
        "temp": lambda: collect_temp(c, temp_days),
        "browsers": lambda: collect_browsers(c),
        "apps": lambda: collect_apps(c),
        "messengers": lambda: collect_messengers(c),
        "winupdate": lambda: collect_winupdate(c, days),
        "drivers": lambda: collect_drivers(c),
        "downloads": lambda: collect_downloads(c, downloads_days),
        "crashdumps": lambda: collect_crashdumps(c),
        "thumbnails": lambda: collect_thumbnails(c),
        "gpucache": lambda: (collect_gpucache(c), collect_steam_shaders(c)),
        "devcache": lambda: collect_devcache(c),
        "prefetch": lambda: collect_prefetch(c, days),
        "oldfiles": lambda: collect_old_junk(c, default_junk_roots(), days, extensions),
    }
    for name, label in COLLECTOR_STEPS:
        if name in categories:
            c.check_cancel()
            if status:
                status(tr(label))
            actions[name]()


# ---------------------------------------------------------------------------
# 4e. Подсказки: крупный «мусор», который безопасно удаляется только штатно
# ---------------------------------------------------------------------------

def _file_size(path: Path) -> int:
    try:
        return os.stat(path).st_size      # для занятых файлов Python читает размер из каталога
    except OSError:
        return 0


def _driverstore_hints() -> list[tuple[int, str, str]]:
    """
    Старые версии видеодрайверов в DriverStore: при каждом обновлении Windows
    оставляет предыдущую копию (по 1–2 ГБ). Считаем всё, кроме самой свежей.
    """
    if not WINDIR:
        return []
    repo = WINDIR / "System32" / "DriverStore" / "FileRepository"
    vendors = {
        "NVIDIA": ("nv_dispi.inf_", "nv_dispig.inf_", "nvlti.inf_", "nvltsi.inf_", "nvami.inf_"),
        "AMD": ("u0",),
    }
    try:
        entries = [e for e in os.scandir(repo) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    hints = []
    for vendor, prefixes in vendors.items():
        found = []
        for e in entries:
            name = e.name.lower()
            if name.startswith(prefixes) and ".inf_amd64_" in name:
                size, _, newest = tree_info(Path(e.path))
                found.append((newest, size))
        if len(found) > 1:
            found.sort()
            wasted = sum(size for _, size in found[:-1])
            hints.append((wasted,
                          tr("Старые версии драйвера {vendor} в DriverStore ({count} шт.)",
                             vendor=vendor, count=len(found) - 1),
                          tr("утилита DriverStore Explorer (RAPR) или pnputil /delete-driver "
                             "oemNN.inf (от администратора)")))
    return hints


def system_hints() -> list[tuple[int, str, str]]:
    """
    То, что программа сама НЕ удаляет, но о чём стоит знать: (размер, что это, как убрать).
    Только чтение.
    """
    hints: list[tuple[int, str, str]] = []
    drive = SYSTEM_DRIVE
    for name, what in (("Windows.old", "Предыдущая версия Windows"),
                       ("$WINDOWS.~BT", "Временные файлы установки Windows"),
                       ("$Windows.~WS", "Временные файлы установки Windows"),
                       ("ESD", "Установочные образы Windows Update")):
        folder = drive / name
        try:
            if folder.is_dir() and not is_reparse_point(folder):
                size, _ = scan_tree(folder)
                if size:
                    hints.append((size, f"{tr(what)} ({folder})",
                                  tr("Параметры → Система → Память → Временные файлы, "
                                     "или cleanmgr /sageset")))
        except OSError:
            continue

    hib = _file_size(drive / "hiberfil.sys")
    if hib > 1024 ** 3:
        hints.append((hib, tr("Файл гибернации hiberfil.sys"),
                      tr("если не пользуетесь гибернацией: powercfg /h off (от администратора)")))

    hints += _driverstore_hints()

    if WINDIR and (WINDIR / "WinSxS").is_dir():
        hints.append((0, tr("Хранилище компонентов WinSxS (старые версии обновлений)"),
                      tr("DISM /Online /Cleanup-Image /StartComponentCleanup "
                         "(от администратора)")))

    if (drive / "System Volume Information").is_dir():
        hints.append((0, tr("Точки восстановления системы"),
                      tr("Свойства системы → Защита системы → Настроить → Удалить")))
    return sorted(hints, key=lambda h: h[0], reverse=True)


# ---------------------------------------------------------------------------
# 4f. Поиск дубликатов (только чтение)
# ---------------------------------------------------------------------------

def _file_hash(path: str, limit: int | None = None) -> bytes | None:
    """BLAKE2b всего файла или первых и последних limit байт."""
    import hashlib
    h = hashlib.blake2b(digest_size=20)
    try:
        with open(long_path(path), "rb") as f:
            if limit is None:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            else:
                h.update(f.read(limit))
                try:
                    f.seek(-limit, os.SEEK_END)
                    h.update(f.read(limit))
                except OSError:
                    pass
    except OSError:
        return None
    return h.digest()


def find_duplicates(root: Path, min_size: int = 1024 * 1024, cancel_event=None,
                    progress=None) -> list[tuple[int, list[str]]]:
    """
    Одинаковые файлы в папке: (размер одной копии, [пути]), по убыванию
    «лишнего» места. Сравнение: размер -> хеш начала и конца -> хеш целиком.
    Облачные заглушки OneDrive и symlink'и пропускаются. Ничего не удаляет.
    """
    def cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    by_size: dict[int, list[str]] = {}
    stack = [root]
    scanned = 0
    while stack:
        if cancelled():
            return []
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                st = entry.stat(follow_symlinks=False)
                attrs = getattr(st, "st_file_attributes", 0)
                if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                    continue
                if attrs & (FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_OFFLINE):
                    continue
                if st.st_size >= min_size:
                    by_size.setdefault(st.st_size, []).append(entry.path)
                    scanned += 1
            except OSError:
                continue
        if progress and scanned % 500 == 0:
            progress(tr("Просмотрено файлов: {n}", n=scanned))

    groups: list[tuple[int, list[str]]] = []
    candidates = [(size, paths) for size, paths in by_size.items() if len(paths) > 1]
    for i, (size, paths) in enumerate(candidates, 1):
        if cancelled():
            return []
        if progress:
            progress(tr("Сравнение содержимого: {i} из {n}", i=i, n=len(candidates)))
        quick: dict[bytes, list[str]] = {}
        for path in paths:
            digest = _file_hash(path, 64 * 1024)
            if digest:
                quick.setdefault(digest, []).append(path)
        for same in quick.values():
            if len(same) < 2:
                continue
            if size <= 128 * 1024:              # начало+конец уже покрыли весь файл
                groups.append((size, sorted(same)))
                continue
            full: dict[bytes, list[str]] = {}
            for path in same:
                if cancelled():
                    return []
                digest = _file_hash(path)
                if digest:
                    full.setdefault(digest, []).append(path)
            groups += [(size, sorted(g)) for g in full.values() if len(g) > 1]
    return sorted(groups, key=lambda g: g[0] * (len(g[1]) - 1), reverse=True)


# ---------------------------------------------------------------------------
# 5. Корзина (отдельная механика — через Shell API)
# ---------------------------------------------------------------------------

SHERB_NOCONFIRMATION = 0x01
SHERB_NOPROGRESSUI = 0x02
SHERB_NOSOUND = 0x04


def recyclebin_stats() -> tuple[int, int, list[str]]:
    """Размер корзины на всех локальных дисках + список файлов для лога."""
    total = files = 0
    sample: list[str] = []
    for drive in _local_drives():
        bin_dir = Path(drive) / "$Recycle.Bin"
        if not bin_dir.is_dir():
            continue
        try:
            sids = list(os.scandir(bin_dir))
        except OSError:
            continue  # чужие SID без прав администратора
        for sid in sids:
            try:
                if not sid.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            size, count = scan_tree(Path(sid.path))
            total += size
            files += count
            if count and len(sample) < 200:
                sample.append(f"{sid.path} ({human(size)}, {count})")
    return total, files, sample


def _local_drives() -> list[str]:
    """Буквы фиксированных дисков (DRIVE_FIXED == 3)."""
    drives = []
    bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(26):
        if not bitmask & (1 << i):
            continue
        root = f"{chr(65 + i)}:\\"
        if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) == 3:
            drives.append(root)
    return drives


def drives_info() -> list[tuple[str, int, int]]:
    """(диск, всего, свободно) для всех локальных дисков."""
    import shutil
    out = []
    for d in _local_drives():
        try:
            u = shutil.disk_usage(d)
            out.append((d, u.total, u.free))
        except OSError:
            continue
    return out


def empty_recyclebin() -> tuple[bool, str]:
    """Очистка корзины штатным API (безопаснее, чем rmtree по $Recycle.Bin)."""
    flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
    try:
        res = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
    except Exception as e:  # noqa: BLE001 — редкий случай отсутствия shell32
        return False, str(e)
    # 0 = OK, 0x8000000A = корзина уже пуста
    if res in (0, -2147418102, 0x8000000A):
        return True, ""
    return False, tr("SHEmptyRecycleBin вернул код 0x{code:08X}", code=res & 0xFFFFFFFF)


def send_to_recycle_bin(path: Path) -> tuple[bool, str]:
    """
    Перемещает файл или папку в корзину (SHFileOperation + FOF_ALLOWUNDO).
    FOF_WANTNUKEWARNING: если корзина не может принять объект (слишком большой,
    сетевой диск), Windows СПРОСИТ, а не удалит молча навсегда.
    """
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                    ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE = 0x3
    FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO = 0x4, 0x10, 0x40
    FOF_NOERRORUI, FOF_WANTNUKEWARNING = 0x400, 0x4000

    buf = ctypes.create_unicode_buffer(os.path.abspath(str(path)) + "\0\0")
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(buf, ctypes.c_void_p)
    op.fFlags = (FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI
                 | FOF_WANTNUKEWARNING)
    try:
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    if res != 0:
        return False, tr("код ошибки 0x{code:X}", code=res)
    if op.fAnyOperationsAborted:
        return False, tr("отменено")
    return True, ""


# ---------------------------------------------------------------------------
# 5b. Анализ занятого места (режим --analyze, только чтение)
# ---------------------------------------------------------------------------

# Известные «тяжёлые» кэши в профиле пользователя: что это и чем чистить.
# Ключ — путь относительно корня анализа, без учёта регистра.
KNOWN_HEAVY: list[tuple[str, str, str]] = [
    (r"AppData\Local\pip\cache", "кэш pip (колёса Python)", "pip cache purge"),
    (r"AppData\Local\uv\cache", "кэш uv", "uv cache clean"),
    (r"AppData\Local\npm-cache", "кэш npm", "npm cache clean --force"),
    (r"AppData\Local\Yarn\Cache", "кэш Yarn", "yarn cache clean"),
    (r"AppData\Local\pnpm-store", "хранилище pnpm", "pnpm store prune"),
    (r".cargo\registry", "кэш Cargo (исходники+архивы crates)", "удалить registry\\cache и registry\\src"),
    (r".rustup\toolchains", "тулчейны Rust", "rustup toolchain uninstall <лишние>"),
    (r".gradle\caches", "кэш Gradle", "удалить caches вручную"),
    (r".m2\repository", "репозиторий Maven", "удалить старые версии"),
    (r".nuget\packages", "пакеты NuGet", "dotnet nuget locals all --clear"),
    (r"AppData\Local\NuGet\v3-cache", "кэш NuGet", "dotnet nuget locals all --clear"),
    (r"go\pkg\mod", "модули Go", "go clean -modcache"),
    (r"AppData\Local\Temp", "временные файлы", "этот скрипт, категория temp"),
    (r"AppData\Local\CrashDumps", "дампы падений", "этот скрипт, категория oldfiles"),
    (r"AppData\Local\Google\Chrome", "профиль и кэш Chrome", "этот скрипт, категория browsers"),
    (r"AppData\Local\Microsoft\Edge", "профиль и кэш Edge", "этот скрипт, категория browsers"),
    (r"AppData\Local\Mozilla", "кэш Firefox", "этот скрипт, категория browsers"),
    (r"AppData\Local\Docker", "образы и данные Docker Desktop", "docker system prune -a"),
    (r"AppData\Local\Packages", "данные UWP-приложений (в т.ч. WSL)", "смотреть подпапки по размеру"),
    (r"AppData\Local\Programs", "установленные программы (VS Code и т.п.)", "удалять только через деинсталлятор"),
    (r"AppData\Roaming\Code", "кэши и логи VS Code", "удалить Cache/CachedData/logs"),
    (r".vscode\extensions", "расширения VS Code", "удалить неиспользуемые"),
    (r"AppData\Roaming\discord", "кэш Discord", "удалить Cache/Code Cache/GPUCache"),
    (r"AppData\Roaming\Slack", "кэш Slack", "удалить Cache/Service Worker"),
    (r"AppData\Local\Spotify", "кэш Spotify", "настройки -> хранилище"),
    (r"AppData\Local\Unity", "кэш Unity", "Unity Hub -> очистка кэша"),
    (r"AppData\Local\UnrealEngine", "DDC Unreal Engine", "удалить DerivedDataCache"),
    (r"AppData\Local\JetBrains", "кэши IDE JetBrains", "Invalidate Caches"),
    (r"AppData\Local\Steam", "кэш Steam", "Steam -> загрузки -> очистить кэш"),
    (r"AppData\Local\Battle.net", "кэш Battle.net", "можно удалять"),
    (r"AppData\Local\EpicGamesLauncher", "кэш Epic Games", "удалить Saved\\webcache"),
    (r"AppData\Local\ConnectedDevicesPlatform", "служебный кэш Windows", "можно удалять"),
    (r"AppData\Local\D3DSCache", "кэш шейдеров DirectX", "пересоздаётся автоматически"),
    (r"AppData\Local\NVIDIA", "кэш шейдеров NVIDIA", "пересоздаётся автоматически"),
    (r"OneDrive", "OneDrive (может быть только в облаке)", "«Освободить место» в контекстном меню"),
    (r"Downloads", "загрузки — обычно главный кандидат", "разобрать вручную"),
]

# Каталоги артефактов сборки — их всегда можно пересоздать из исходников
BUILD_DIR_NAMES = {"target", "node_modules", ".venv", "venv", "__pycache__",
                   ".next", ".nuxt", "dist", "build", "out", "DerivedDataCache",
                   ".pytest_cache", ".mypy_cache", "cmake-build-debug", "cmake-build-release"}

# Файл выгружен в облако и физически места не занимает
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
FILE_ATTRIBUTE_OFFLINE = 0x00001000


def _walk_sizes(root: Path, top_files: int = 20):
    """
    Один проход по дереву: размеры всех папок, крупнейшие файлы, объём облачных
    заглушек. Возвращает (sizes, counts, largest_files, cloud_bytes, errors).
    Reparse point'ы не разворачиваются — иначе legacy-junction'ы в профиле
    (`Application Data`, `My Documents`) уводят в бесконечную рекурсию.
    """
    import heapq

    sizes: dict[str, int] = {}
    counts: dict[str, int] = {}
    largest: list[tuple[int, str]] = []
    cloud = 0
    errors = 0

    def walk(path: Path) -> tuple[int, int]:
        nonlocal cloud, errors
        total = count = 0
        try:
            entries = list(os.scandir(path))
        except OSError:
            errors += 1
            return 0, 0
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    child = Path(entry.path)
                    if is_reparse_point(child):
                        continue
                    sub_size, sub_count = walk(child)
                    total += sub_size
                    count += sub_count
                else:
                    st = entry.stat(follow_symlinks=False)
                    attrs = getattr(st, "st_file_attributes", 0)
                    # облачные заглушки OneDrive не занимают места на диске
                    if attrs & (FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_OFFLINE):
                        cloud += st.st_size
                        continue
                    total += st.st_size
                    count += 1
                    if len(largest) < top_files:
                        heapq.heappush(largest, (st.st_size, entry.path))
                    elif st.st_size > largest[0][0]:
                        heapq.heappushpop(largest, (st.st_size, entry.path))
            except OSError:
                errors += 1
                continue
        key = os.path.normcase(str(path))
        sizes[key] = total
        counts[key] = count
        return total, count

    walk(root)
    return sizes, counts, sorted(largest, reverse=True), cloud, errors


def analyze_data(root: Path, depth: int = 2, top: int = 15) -> dict:
    """
    Считает, чем занято место в папке, и возвращает готовые к показу структуры.
    Ничего не удаляет. Используется и CLI (--analyze), и графическим интерфейсом.
    """
    start = time.time()
    sizes, counts, largest, cloud, errors = _walk_sizes(root)
    root_key = os.path.normcase(str(root))
    total = sizes.get(root_key, 0)

    def children(parent: Path) -> list[tuple[int, Path]]:
        """Прямые подпапки с их размерами, по убыванию."""
        out = []
        try:
            for entry in os.scandir(parent):
                if not entry.is_dir(follow_symlinks=False) or is_reparse_point(Path(entry.path)):
                    continue
                size = sizes.get(os.path.normcase(entry.path), 0)
                if size:
                    out.append((size, Path(entry.path)))
        except OSError:
            return []
        return sorted(out, reverse=True)

    # крупнейшие папки: верхний уровень + значимые подпапки каждой
    folders: list[tuple[int, Path, list[tuple[int, Path]]]] = []
    for size, path in children(root)[:top]:
        subs = []
        if depth > 1:
            for sub_size, sub in children(path)[:5]:
                if sub_size < size * 0.08:      # мелочь не засоряет вывод
                    break
                subs.append((sub_size, sub))
        folders.append((size, path, subs))

    # артефакты сборки: восстанавливаются одной командой сборки
    build_dirs = sorted(
        ((size, key) for key, size in sizes.items()
         if size >= 100 * 1024 ** 2
         and os.path.basename(key) in BUILD_DIR_NAMES
         and "\\appdata\\" not in key),
        reverse=True,
    )
    # выбрасываем вложенные (target внутри node_modules и т.п.)
    build: list[tuple[int, str]] = []
    for size, key in build_dirs:
        if not any(key.startswith(parent + os.sep) for _, parent in build):
            build.append((size, key))

    # известные кэши, о которых мы знаем, что это и чем чистить
    known = sorted(
        ((sizes.get(os.path.normcase(str(root / rel)), 0), rel, tr(what), tr(how))
         for rel, what, how in KNOWN_HEAVY
         if sizes.get(os.path.normcase(str(root / rel)), 0) > 50 * 1024 ** 2),
        reverse=True,
    )

    return {
        "root": root,
        "total": total,
        "files": counts.get(root_key, 0),
        "cloud": cloud,
        "errors": errors,
        "elapsed": time.time() - start,
        "folders": folders,
        "largest": largest,
        "build": build,
        "known": known,
    }


def analyze(root: Path, depth: int = 2, top: int = 15) -> int:
    """Консольный вывод анализа (режим --analyze)."""
    if not root.is_dir():
        print(tr("Папка не найдена: {path}", path=root))
        return 1

    print("\n" + tr("Анализ {path} … (может занять пару минут)", path=root))
    data = analyze_data(root, depth, top)
    total = data["total"]

    line = tr("Готово за {sec:.1f} с. Занято: {size}, файлов: {files}",
              sec=data["elapsed"], size=human(total), files=data["files"])
    if data["errors"]:
        line += tr(", пропущено по правам: {n}", n=data["errors"])
    print(line)
    if data["cloud"]:
        print(tr("Плюс {size} в облачных заглушках (OneDrive) — места на диске не занимают.",
                 size=human(data["cloud"])))

    print("\n" + "=" * 78)
    print(tr("КРУПНЕЙШИЕ ПАПКИ (глубина {depth})", depth=depth))
    print("=" * 78)
    for size, path, subs in data["folders"]:
        share = size / total * 100 if total else 0
        print(f"{human(size):>12}  {share:5.1f}%  {path.name}")
        for sub_size, sub in subs:
            print(f"{human(sub_size):>12}          └─ {sub.name}")

    print("\n" + "=" * 78)
    print(tr("КРУПНЕЙШИЕ ОТДЕЛЬНЫЕ ФАЙЛЫ"))
    print("=" * 78)
    for size, path in data["largest"]:
        print(f"{human(size):>12}  {_rel(path, root)}")

    if data["build"]:
        print("\n" + "=" * 78)
        print(tr("КАТАЛОГИ СБОРКИ — удаляются безопасно, пересоздаются сборкой"))
        print("=" * 78)
        for size, key in data["build"][:15]:
            print(f"{human(size):>12}  {_rel(key, root)}")
        print(f"{'':>12}  " + tr("target → cargo clean; node_modules → npm ci; "
                                 "build/dist → пересобрать"))

    print("\n" + "=" * 78)
    print(tr("ИЗВЕСТНЫЕ КЭШИ — что это и чем чистить"))
    print("=" * 78)
    if not data["known"]:
        print("  " + tr("Ничего крупного из известного списка не найдено."))
    for size, rel, what, how in data["known"]:
        print(f"{human(size):>12}  {rel}")
        print(f"{'':>12}  " + tr("{what}; чистить: {how}", what=what, how=how))
    print()
    return 0


def _rel(path: Path | str, root: Path) -> str:
    """Путь относительно корня анализа (на другом диске — как есть)."""
    try:
        return os.path.relpath(str(path), str(root))
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------
# 6. Удаление
# ---------------------------------------------------------------------------

class Journal:
    """Лог всех удалённых путей — на случай разбора «а куда делся файл?»."""

    MAX_SIZE = 10 * 1024 ** 2          # больше 10 МБ — переименовываем в .old.txt

    def __init__(self, path: Path, dry_run: bool, mode: str = ""):
        self.path = path
        self.dry_run = dry_run
        self._rotate()
        self.fh = open(path, "a", encoding="utf-8", newline="")
        mode = mode or ("DRY-RUN" if dry_run else "DELETE")
        self.write(f"\n{'=' * 78}")
        self.write(f"# {datetime.now():%Y-%m-%d %H:%M:%S} | mode: {mode} | v{__version__}")
        self.write(f"# command: {' '.join(sys.argv)}")
        self.write("=" * 78)

    def _rotate(self) -> None:
        """Журнал не должен расти бесконечно: храним текущий и один предыдущий."""
        try:
            if self.path.stat().st_size > self.MAX_SIZE:
                os.replace(self.path, self.path.with_suffix(".old" + self.path.suffix))
        except OSError:
            pass

    def write(self, line: str) -> None:
        self.fh.write(line + "\n")

    def deleted(self, path: Path | str, size: int, category: str) -> None:
        self.write(f"DEL\t{category}\t{size}\t{path}")

    def recycled(self, path: Path | str, size: int, category: str) -> None:
        self.write(f"RCY\t{category}\t{size}\t{path}")

    def error(self, path: Path | str, message: str) -> None:
        self.write(f"ERR\t{path}\t{message}")

    def close(self) -> None:
        self.fh.flush()
        self.fh.close()


def _force_writable(path: Path) -> None:
    """Снимаем атрибут «только чтение» — частая причина отказа в удалении."""
    try:
        os.chmod(long_path(path), stat.S_IWRITE)
    except OSError:
        pass


def delete_target(target: Target, journal: Journal,
                  recycle: bool = False) -> tuple[int, int, int]:
    """
    Удаляет файл или дерево. Возвращает (освобождено_байт, удалено_файлов, ошибок).
    recycle=True — переместить в корзину (место при этом НЕ освобождается).
    Занятые системой файлы пропускаются с предупреждением — программа не падает.
    """
    freed = deleted = errors = 0
    path = target.path

    if recycle:
        ok, err = send_to_recycle_bin(path)
        if ok:
            journal.recycled(path, target.size, target.category)
            return target.size, target.files, 0
        journal.error(path, tr("в корзину не перемещено: {err}", err=err))
        return 0, 0, 1

    def rm_file(p: Path) -> None:
        nonlocal freed, deleted, errors
        try:
            size = os.lstat(p).st_size
        except OSError:
            size = 0
        try:
            os.unlink(long_path(p))
        except PermissionError:
            _force_writable(p)
            try:
                os.unlink(long_path(p))
            except OSError as e:
                errors += 1
                journal.error(p, tr("занят или нет прав: {err}", err=e.strerror))
                return
        except OSError as e:
            errors += 1
            journal.error(p, e.strerror or str(e))
            return
        freed += size
        deleted += 1
        journal.deleted(p, size, target.category)

    def rm_dir(p: Path) -> None:
        nonlocal errors
        try:
            os.rmdir(long_path(p))
        except OSError as e:
            errors += 1
            journal.error(p, tr("папка не удалена: {err}", err=e.strerror))

    # symlink/junction: удаляем только сам линк, внутрь не заходим
    if is_reparse_point(path):
        try:
            os.rmdir(long_path(path)) if path.is_dir() else os.unlink(long_path(path))
            journal.deleted(path, 0, target.category + " (link)")
        except OSError as e:
            errors += 1
            journal.error(path, e.strerror or str(e))
        return freed, deleted, errors

    if path.is_dir():
        # обход снизу вверх: сначала файлы, потом пустые папки
        dirs_to_remove: list[Path] = []
        stack = [path]
        while stack:
            current = stack.pop()
            dirs_to_remove.append(current)
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        child = Path(entry.path)
                        try:
                            if entry.is_dir(follow_symlinks=False) and not is_reparse_point(child):
                                stack.append(child)
                            else:
                                rm_file(child)
                        except OSError as e:
                            errors += 1
                            journal.error(child, str(e))
            except OSError as e:
                errors += 1
                journal.error(current, tr("нет доступа: {err}", err=e.strerror))
        for d in reversed(dirs_to_remove):
            rm_dir(d)
    else:
        rm_file(path)

    return freed, deleted, errors


def new_stats() -> dict[str, int]:
    return {"freed": 0, "files": 0, "errors": 0}


def clean(targets: list[Target], journal: Journal, empty_bin: bool = False,
          recycle: bool = False, cancel_event=None, progress_cb=None) -> dict[str, dict[str, int]]:
    """
    Общий цикл удаления для CLI, GUI и автоочистки.
    Корзина очищается ПЕРВОЙ — иначе в режиме recycle мы бы сразу стёрли
    только что перемещённое туда.
    """
    stats: dict[str, dict[str, int]] = {}
    if empty_bin:
        if progress_cb:
            progress_cb(0, len(targets), tr("Очистка корзины…"))
        before, files, sample = recyclebin_stats()
        for line in sample:
            journal.write(f"DEL\trecyclebin\t-\t{line}")
        ok, err = empty_recyclebin()
        s = stats.setdefault("recyclebin", new_stats())
        if ok:
            after, _, _ = recyclebin_stats()
            s["freed"] += max(before - after, 0)
            s["files"] += files
        else:
            s["errors"] += 1
            journal.error("$Recycle.Bin", err)

    total = len(targets)
    for i, t in enumerate(targets, 1):
        if cancel_event is not None and cancel_event.is_set():
            journal.write(f"# {tr('остановлено пользователем')}: {i - 1}/{total}")
            break
        if progress_cb:
            progress_cb(i, total, str(t.path))
        freed, deleted, errors = delete_target(t, journal, recycle)
        s = stats.setdefault(t.category, new_stats())
        s["freed"] += freed
        s["files"] += deleted
        s["errors"] += errors
    return stats


# ---------------------------------------------------------------------------
# 7. Вывод и отчёты
# ---------------------------------------------------------------------------

CATEGORY_TITLES = {
    "temp": "Временные файлы Windows",
    "browsers": "Кэш браузеров",
    "apps": "Кэш программ (Discord, Steam, VS Code…)",
    "messengers": "Кэш Telegram и AyuGram",
    "drivers": "Остатки установщиков драйверов",
    "downloads": "Старые установщики и архивы в «Загрузках»",
    "crashdumps": "Дампы падений и отчёты об ошибках",
    "recyclebin": "Корзина",
    "winupdate": "Windows Update (кэш и логи)",
    "oldfiles": "Старые .tmp/.log/.dmp/.bak",
    "thumbnails": "Кэш миниатюр",
    "prefetch": "Prefetch",
    "gpucache": "Кэш шейдеров (NVIDIA/AMD/DirectX/Steam)",
    "devcache": "Кэши пакетных менеджеров",
    "custom": "Пользовательские папки",
}


def cat_title(cat: str) -> str:
    """Название категории на текущем языке."""
    return tr(CATEGORY_TITLES.get(cat, cat))


def progress(done: int, total: int, label: str, enabled: bool) -> None:
    """Однострочный прогресс-бар в консоли."""
    if not enabled or not total:
        return
    width = 28
    filled = int(width * done / total)
    bar = "#" * filled + "." * (width - filled)
    label = label if len(label) <= 46 else "…" + label[-45:]
    sys.stdout.write(f"\r[{bar}] {done}/{total}  {label:<46.46}")
    sys.stdout.flush()
    if done == total:
        sys.stdout.write("\r" + " " * (width + 60) + "\r")
        sys.stdout.flush()


def print_plan(targets: list[Target], rb_size: int, rb_files: int, top: int,
               dry_run: bool = True) -> int:
    """Печатает план очистки и возвращает суммарный объём."""
    by_cat: dict[str, list[Target]] = {}
    for t in targets:
        by_cat.setdefault(t.category, []).append(t)

    total = sum(t.size for t in targets) + rb_size
    print()
    print("=" * 78)
    print(tr("ПЛАН ОЧИСТКИ (сухой прогон — ничего не удалено)") if dry_run
          else tr("ПЛАН ОЧИСТКИ (будет удалено после подтверждения)"))
    print("=" * 78)

    for cat in CATEGORIES + ["custom"]:
        items = by_cat.get(cat)
        if not items and not (cat == "recyclebin" and rb_size):
            continue
        if cat == "recyclebin":
            print("\n" + tr("{title}: {size} (файлов: {files})",
                            title=cat_title(cat), size=human(rb_size), files=rb_files))
            continue
        size = sum(t.size for t in items)
        files = sum(t.files for t in items)
        print("\n" + tr("{title}: {size} (объектов: {count}, файлов: {files})",
                        title=cat_title(cat), size=human(size), count=len(items), files=files))
        ordered = sorted(items, key=lambda x: x.size, reverse=True)
        for t in ordered[:top]:
            note = f"  [{t.note}]" if t.note else ""
            print(f"    {human(t.size):>12}  {t.path}{note}")
        if len(items) > top:
            rest = sum(x.size for x in ordered[top:])
            print(f"    {'…':>12}  " + tr("ещё {n} объект(ов) на {size}",
                                          n=len(items) - top, size=human(rest)))
        if cat in UNCHECKED_BY_DEFAULT:
            print(f"    {'':>12}  " + tr("⚠ это ваши файлы — проверьте список перед удалением"))

    print("\n" + "-" * 78)
    print(tr("ИТОГО МОЖНО ОСВОБОДИТЬ: {size}", size=human(total)))
    print("-" * 78)
    return total


def print_report(stats: dict[str, dict[str, int]], elapsed: float, log_path: Path,
                 recycle: bool = False) -> None:
    print()
    print("=" * 78)
    print(tr("ОТЧЁТ ОБ ОЧИСТКЕ"))
    print("=" * 78)
    total_freed = total_files = total_errors = 0
    for cat, s in stats.items():
        if not s["freed"] and not s["errors"]:
            continue
        print(f"  {cat_title(cat):<40} {human(s['freed']):>12}  "
              + tr("файлов: {files:<7} ошибок: {errors}", files=s["files"], errors=s["errors"]))
        total_freed += s["freed"]
        total_files += s["files"]
        total_errors += s["errors"]
    print("-" * 78)
    if recycle:
        print("  " + tr("ПЕРЕМЕЩЕНО В КОРЗИНУ: {size} — место освободится после её очистки",
                        size=human(total_freed)))
    else:
        print("  " + tr("ОСВОБОЖДЕНО: {size}  ({gb:.2f} ГБ)",
                        size=human(total_freed), gb=total_freed / 1024 ** 3))
    print("  " + tr("Удалено файлов: {files}, пропущено из-за ошибок доступа: {errors}",
                    files=total_files, errors=total_errors))
    print("  " + tr("Время: {sec:.1f} с", sec=elapsed))
    print("  " + tr("Журнал удалений: {path}", path=log_path))
    print("=" * 78)


def print_duplicates(groups: list[tuple[int, list[str]]], top: int) -> None:
    wasted = sum(size * (len(paths) - 1) for size, paths in groups)
    print("\n" + "=" * 78)
    print(tr("ДУБЛИКАТЫ: групп {n}, лишнее место {size}", n=len(groups), size=human(wasted)))
    print("=" * 78)
    for size, paths in groups[:top]:
        print("\n" + tr("{size} × {n} копий", size=human(size), n=len(paths)))
        for p in paths:
            print(f"    {p}")
    if len(groups) > top:
        print("\n" + tr("… ещё {n} групп", n=len(groups) - top))
    print("\n" + tr("Программа дубликаты не удаляет — решите сами, какую копию оставить."))


def free_space() -> int:
    """Свободно на системном диске, байт."""
    try:
        return __import__("shutil").disk_usage(str(SYSTEM_DRIVE)).free
    except OSError:
        return 0


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


BROWSER_PROCESSES = {"chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox",
                     "brave.exe": "Brave", "browser.exe": "Yandex", "opera.exe": "Opera",
                     "vivaldi.exe": "Vivaldi"}
APP_PROCESSES = {"discord.exe": "Discord", "slack.exe": "Slack", "ms-teams.exe": "Teams",
                 "teams.exe": "Teams", "code.exe": "VS Code", "spotify.exe": "Spotify",
                 "steam.exe": "Steam", "epicgameslauncher.exe": "Epic Games",
                 "cursor.exe": "Cursor", "zoom.exe": "Zoom"}
MESSENGER_PROCESSES = {"telegram.exe": "Telegram", "ayugram.exe": "AyuGram",
                       "64gram.exe": "64Gram", "kotatogram.exe": "Kotatogram"}


def running_process_names() -> set[str]:
    """Имена запущенных .exe в нижнем регистре."""
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"],
                             capture_output=True, text=True, timeout=20,
                             encoding="oem", errors="replace",
                             creationflags=0x08000000).stdout.lower()
    except (OSError, subprocess.SubprocessError):
        return set()
    names = set()
    for line in out.splitlines():
        if line.startswith('"'):
            names.add(line[1:].split('"', 1)[0])
    return names


def running_browsers(watch: dict[str, str] | None = None) -> list[str]:
    """Какие из программ запущены — их кэш лучше чистить при закрытом окне."""
    watch = watch or BROWSER_PROCESSES
    running = running_process_names()
    return sorted({name for exe, name in watch.items() if exe in running})


def busy_programs(categories: list[str]) -> list[str]:
    """Запущенные программы, мешающие очистке выбранных категорий."""
    watch: dict[str, str] = {}
    if "browsers" in categories:
        watch.update(BROWSER_PROCESSES)
    if "apps" in categories:
        watch.update(APP_PROCESSES)
    if "messengers" in categories:
        watch.update(MESSENGER_PROCESSES)
    return running_browsers(watch) if watch else []


# ---------------------------------------------------------------------------
# 8. CLI
# ---------------------------------------------------------------------------

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=tr("Очистка диска C: от временных и мусорных файлов (Windows 10/11)."),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=tr("По умолчанию — сухой прогон. Для реального удаления добавьте --apply."),
    )
    p.add_argument("--analyze", metavar="DIR", nargs="?", const=str(USERPROFILE or SYSTEM_DRIVE),
                   help=tr("только анализ: показать, чем занято место в папке "
                           "(по умолчанию — профиль пользователя). Ничего не удаляет."))
    p.add_argument("--duplicates", metavar="DIR",
                   help=tr("найти одинаковые файлы в папке (только показ)"))
    p.add_argument("--min-size", type=float, default=1,
                   help=tr("минимальный размер файла для поиска дубликатов, МБ (по умолчанию 1)"))
    p.add_argument("--depth", type=int, default=2,
                   help=tr("глубина дерева в режиме --analyze (по умолчанию 2)"))
    p.add_argument("--apply", action="store_true",
                   help=tr("реально удалять (иначе только показать план)"))
    p.add_argument("--yes", action="store_true",
                   help=tr("не спрашивать подтверждение (для планировщика задач)"))
    p.add_argument("--recycle", action="store_true",
                   help=tr("перемещать в корзину вместо удаления (место не освобождается)"))
    p.add_argument("--days", type=float, default=7,
                   help=tr("удалять .tmp/.log/.dmp/.bak старше N дней (по умолчанию 7)"))
    p.add_argument("--temp-days", type=float, default=1,
                   help=tr("минимальный возраст объектов в %%TEMP%% в днях (по умолчанию 1)"))
    p.add_argument("--downloads-days", type=float, default=30,
                   help=tr("возраст установщиков в «Загрузках» в днях (по умолчанию 30)"))
    p.add_argument("--categories", default=",".join(DEFAULT_CATEGORIES),
                   help=tr("через запятую: {list} (или all)", list=", ".join(CATEGORIES)))
    p.add_argument("--skip", default="",
                   help=tr("исключить категории через запятую"))
    p.add_argument("--exclude", action="append", default=[], metavar="DIR",
                   help=tr("никогда не трогать эту папку (можно указать несколько раз)"))
    p.add_argument("--path", action="append", default=[], metavar="DIR",
                   help=tr("дополнительная папка для очистки (можно указать несколько раз)"))
    p.add_argument("--path-any-ext", action="store_true",
                   help=tr("в папках из --path удалять любые файлы старше --days, "
                           "а не только мусорные расширения"))
    p.add_argument("--ext", default="",
                   help=tr("переопределить список расширений, например: .tmp,.log,.dmp"))
    p.add_argument("--log", default="", metavar="FILE",
                   help=tr("путь к журналу удалений (по умолчанию рядом со скриптом)"))
    p.add_argument("--top", type=int, default=10,
                   help=tr("сколько крупнейших объектов показывать в каждой категории"))
    p.add_argument("--lang", choices=["ru", "en"], default=None,
                   help=tr("язык вывода (по умолчанию — язык Windows)"))
    p.add_argument("--no-progress", action="store_true", help=tr("без прогресс-бара"))
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args(argv)


def resolve_categories(args: argparse.Namespace) -> list[str]:
    raw = args.categories.strip().lower()
    chosen = CATEGORIES[:] if raw == "all" else [c.strip() for c in raw.split(",") if c.strip()]
    unknown = [c for c in chosen if c not in CATEGORIES]
    if unknown:
        sys.exit(tr("Неизвестные категории: {bad}. Доступно: {ok}",
                    bad=", ".join(unknown), ok=", ".join(CATEGORIES)))
    for c in (s.strip() for s in args.skip.lower().split(",") if s.strip()):
        if c in chosen:
            chosen.remove(c)
    return chosen


def confirm(total: int, recycle: bool = False) -> bool:
    """Явное подтверждение: нужно набрать слово целиком."""
    word = tr("УДАЛИТЬ")
    print("\n" + tr("Будет удалено примерно {size}.", size=human(total)))
    if recycle:
        print(tr("Объекты будут перемещены в корзину — их можно восстановить."))
    else:
        print(tr("Отменить удаление после подтверждения будет НЕЛЬЗЯ (корзина не используется)."))
    try:
        answer = input(tr("Введите {word} для подтверждения (или Enter для отмены): ",
                          word=word)).strip()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.upper() == word


def _preparse_lang(argv: list[str] | None) -> None:
    """Язык нужен ещё до argparse — чтобы --help был на нужном языке."""
    argv = sys.argv[1:] if argv is None else argv
    lang = None
    for i, a in enumerate(argv):
        if a == "--lang" and i + 1 < len(argv):
            lang = argv[i + 1]
        elif a.startswith("--lang="):
            lang = a.split("=", 1)[1]
    set_language(lang)


def main(argv: list[str] | None = None) -> int:
    # Вывод в файл/конвейер идёт в кодировке ANSI: символ, которого в ней нет,
    # не должен ронять программу — заменяем его на «?»
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    _preparse_lang(argv)
    args = parse_args(argv)

    # Режимы только для чтения отрабатывают отдельно
    if args.analyze:
        return analyze(Path(args.analyze).expanduser(), depth=args.depth, top=args.top)
    if args.duplicates:
        root = Path(args.duplicates).expanduser()
        if not root.is_dir():
            print(tr("Папка не найдена: {path}", path=root))
            return 1
        print(tr("Поиск дубликатов в {path} …", path=root))
        groups = find_duplicates(root, int(args.min_size * 1024 * 1024))
        print_duplicates(groups, args.top)
        return 0

    categories = resolve_categories(args)
    show_progress = not args.no_progress and sys.stdout.isatty()

    extensions = ({e if e.startswith(".") else "." + e
                   for e in (x.strip().lower() for x in args.ext.split(",")) if e}
                  or JUNK_EXTENSIONS) if args.ext else JUNK_EXTENSIONS

    log_path = Path(args.log) if args.log else Path(__file__).resolve().parent / "cleanup_c_log.txt"

    mode = tr("УДАЛЕНИЕ") if args.apply else tr("СУХОЙ ПРОГОН")
    if args.apply and args.recycle:
        mode = tr("В КОРЗИНУ")
    print(tr("Очистка диска {drive}  |  режим: {mode}", drive=SYSTEM_DRIVE, mode=mode))
    print(tr("Категории: {list}", list=", ".join(categories) or "—"))
    print(tr("Права администратора: {v}", v=tr("да") if is_admin()
             else tr("НЕТ (часть системных папок будет пропущена)")))

    busy = busy_programs(categories)
    if busy:
        print(tr("ВНИМАНИЕ: запущены {list} — часть кэша будет занята и пропущена.",
                 list=", ".join(busy)))

    # --- сканирование -------------------------------------------------------
    print("\n" + tr("Сканирование…"))
    c = Collector(exclusions=args.exclude)
    scan_start = time.time()

    run_collectors(c, categories, args.days, args.temp_days, extensions,
                   downloads_days=args.downloads_days)

    # пользовательские папки
    custom_roots = [Path(p).expanduser() for p in args.path]
    if custom_roots:
        before = len(c.targets)
        collect_old_junk(c, custom_roots, args.days, extensions, args.path_any_ext)
        for t in c.targets[before:]:
            t.category = "custom"

    rb_size = rb_files = 0
    rb_sample: list[str] = []
    if "recyclebin" in categories:
        rb_size, rb_files, rb_sample = recyclebin_stats()

    print(tr("Сканирование завершено за {sec:.1f} с. Найдено объектов: {n}",
             sec=time.time() - scan_start, n=len(c.targets)))
    if c.excluded:
        print(tr("Пропущено по вашим исключениям: {n}", n=c.excluded))

    if c.skipped:
        print("\n" + tr("Пропущено/заблокировано ({n}):", n=len(c.skipped)))
        for line in c.skipped[:15]:
            print(f"  - {line}")
        if len(c.skipped) > 15:
            print("  " + tr("… ещё {n}", n=len(c.skipped) - 15))

    total = print_plan(c.targets, rb_size, rb_files, args.top, dry_run=not args.apply)

    hints = system_hints()
    if hints:
        print("\n" + tr("МОЖНО ОСВОБОДИТЬ ВРУЧНУЮ (программа это не удаляет):"))
        for size, what, how in hints:
            print(f"    {human(size) if size else '':>12}  {what}")
            print(f"    {'':>12}  → {how}")

    if not c.targets and not rb_size:
        print(tr("Нечего удалять — диск уже чистый."))
        return 0

    # --- сухой прогон: пишем план в журнал и выходим ------------------------
    if not args.apply:
        journal = Journal(log_path, dry_run=True)
        for t in c.targets:
            journal.write(f"PLAN\t{t.category}\t{t.size}\t{t.path}")
        for line in rb_sample:
            journal.write(f"PLAN\trecyclebin\t-\t{line}")
        journal.close()
        print("\n" + tr("Это был сухой прогон. План записан в {path}", path=log_path))
        print(tr("Для реального удаления запустите ту же команду с ключом --apply"))
        return 0

    if not args.yes and not confirm(total, args.recycle):
        print(tr("Отменено пользователем. Ничего не удалено."))
        return 1

    # --- удаление -----------------------------------------------------------
    journal = Journal(log_path, dry_run=False, mode="RECYCLE" if args.recycle else "")
    free_before = free_space()
    start = time.time()
    stats = clean(c.targets, journal, empty_bin="recyclebin" in categories and bool(rb_size),
                  recycle=args.recycle,
                  progress_cb=lambda d, t, label: progress(d, t, Path(label).name, show_progress))
    journal.write(f"# end {datetime.now():%Y-%m-%d %H:%M:%S}")
    journal.close()

    print_report(stats, time.time() - start, log_path, args.recycle)
    delta = free_space() - free_before
    if delta:
        print("  " + tr("Свободное место на {drive} изменилось на {delta} (сейчас свободно {free})",
                        drive=SYSTEM_DRIVE, delta=human(delta), free=human(free_space())))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n" + tr("Прервано пользователем."))
        sys.exit(130)
