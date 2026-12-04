#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cleanup_gui.py — графическая оболочка (PyQt6) к cleanup_c.py.

Вся логика поиска, проверок безопасности и удаления берётся из cleanup_c.py:
здесь только интерфейс. Тяжёлые операции вынесены в QThread, чтобы окно не
подвисало на сканировании 500 ГБ.

Запуск:        python cleanup_gui.py
Автоочистка:   python cleanup_gui.py --auto   (без окна, настройки — из сохранённых)
Требует:       pip install PyQt6
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

# Репозиторий для проверки обновлений: "владелец/имя" на GitHub.
# Пусто — проверка отключена. Заполните после публикации.
UPDATE_REPO = ""

TASK_NAME = "DiskCleaner Auto"


def resource_dir() -> Path:
    """Где лежат файлы приложения: во frozen-сборке это распакованный _MEIPASS."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def app_dir() -> Path:
    """Папка самой программы: рядом с .exe в сборке, рядом со скриптом — в исходниках."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def log_location() -> Path:
    """
    Куда писать журнал удалений. Рядом с .exe, если туда можно писать
    (флешка, Загрузки), иначе — в %LOCALAPPDATA%: в Program Files прав не будет.
    """
    folder = app_dir()
    probe = folder / ".write_probe"
    try:
        with open(probe, "w", encoding="utf-8"):
            pass
        probe.unlink()
        return folder / "cleanup_log.txt"
    except OSError:
        fallback = Path(os.environ.get("LOCALAPPDATA", app_dir())) / "DiskCleaner"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback / "cleanup_log.txt"


# Движок лежит рядом со скриптом (или внутри сборки)
sys.path.insert(0, str(resource_dir()))
try:
    import cleanup_c as engine
    from i18n import set_language, tr
except ImportError:
    sys.exit("cleanup_c.py and i18n.py must be next to cleanup_gui.py")

from PyQt6.QtCore import QSettings, Qt, QThread, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QAction, QColor, QIcon, QPalette  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QFileDialog, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QMainWindow, QMenu,
    QMessageBox, QProgressBar, QPushButton, QSpinBox, QStatusBar, QStyle,
    QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

# Сколько отдельных строк показываем в категории; остальное сворачивается в одну
ROWS_PER_CATEGORY = 300

CATEGORY_HINTS = {
    "temp": "Содержимое %TEMP%, C:\\Windows\\Temp и временные папки приложений Store",
    "browsers": "Кэш Chrome, Edge, Firefox, Opera, Yandex, Brave, Vivaldi "
                "(пароли, история и вкладки не трогаются)",
    "apps": "Кэш Discord, Steam, VS Code, Spotify, Epic и других программ — "
            "находится автоматически. Логины и настройки не трогаются",
    "messengers": "Фото и видео из чатов Telegram/AyuGram — скачаются заново при "
                  "открытии. Переписка и аккаунты не трогаются",
    "recyclebin": "Очищается системным API, восстановить будет нельзя",
    "winupdate": "Скачанные пакеты обновлений, кэш оптимизации доставки, логи CBS/DISM",
    "drivers": "C:\\NVIDIA и C:\\AMD — распакованные установщики драйверов",
    "crashdumps": "Дампы падений (.dmp, MEMORY.DMP) и отчёты об ошибках Windows",
    "oldfiles": ".tmp/.log/.dmp/.bak старше указанного числа дней",
    "thumbnails": "thumbcache_*.db — Windows пересоздаст сам",
    "prefetch": "Ускоряет запуск программ; чистить не обязательно",
    "gpucache": "Скомпилированные шейдеры NVIDIA/AMD/DirectX и Steam",
    "devcache": "pip, uv, npm, cargo, gradle, maven — придётся качать заново",
    "downloads": "Установщики, архивы и образы в «Загрузках» — ничего не отмечается "
                 "автоматически, выбирайте сами",
}

ROLE_TARGETS = Qt.ItemDataRole.UserRole      # список Target в строке дерева
ROLE_KIND = Qt.ItemDataRole.UserRole + 1     # 'category' | 'target' | 'group' | 'recyclebin' | 'hints'
ROLE_SIZE = Qt.ItemDataRole.UserRole + 2


# ---------------------------------------------------------------------------
# Настройки (реестр: HKCU\Software\DiskCleaner)
# ---------------------------------------------------------------------------

class Settings:
    """Тонкая обёртка над QSettings с типами и значениями по умолчанию."""

    def __init__(self):
        self.q = QSettings("DiskCleaner", "DiskCleaner")

    def _list(self, key: str, default: list[str]) -> list[str]:
        value = self.q.value(key, None)
        if value is None:
            return list(default)
        if isinstance(value, str):
            return [value] if value else []
        return [str(v) for v in value]

    def _int(self, key: str, default: int) -> int:
        try:
            return int(self.q.value(key, default))
        except (TypeError, ValueError):
            return default

    def _bool(self, key: str, default: bool) -> bool:
        value = self.q.value(key, default)
        if isinstance(value, str):
            return value.lower() in ("1", "true", "yes")
        return bool(value)

    @property
    def categories(self) -> list[str]:
        cats = self._list("categories", engine.DEFAULT_CATEGORIES)
        return [c for c in cats if c in engine.CATEGORIES]

    @categories.setter
    def categories(self, v: list[str]) -> None:
        self.q.setValue("categories", v)

    days = property(lambda s: s._int("days", 7), lambda s, v: s.q.setValue("days", v))
    temp_days = property(lambda s: s._int("temp_days", 1),
                         lambda s, v: s.q.setValue("temp_days", v))
    downloads_days = property(lambda s: s._int("downloads_days", 30),
                              lambda s, v: s.q.setValue("downloads_days", v))
    recycle = property(lambda s: s._bool("recycle", False),
                       lambda s, v: s.q.setValue("recycle", v))
    check_updates = property(lambda s: s._bool("check_updates", True),
                             lambda s, v: s.q.setValue("check_updates", v))
    language = property(lambda s: str(s.q.value("language", "auto")),
                        lambda s, v: s.q.setValue("language", v))
    extra_paths = property(lambda s: s._list("extra_paths", []),
                           lambda s, v: s.q.setValue("extra_paths", v))
    exclusions = property(lambda s: s._list("exclusions", []),
                          lambda s, v: s.q.setValue("exclusions", v))


def apply_language(settings: Settings) -> None:
    lang = settings.language
    set_language(None if lang == "auto" else lang)


# ---------------------------------------------------------------------------
# Автоочистка по расписанию (без окна)
# ---------------------------------------------------------------------------

def run_auto() -> int:
    """
    Запуск из Планировщика заданий: те же категории, что выбраны в окне,
    но без корзины и «Загрузок» (engine.NEVER_AUTO) и всегда безвозвратно.
    """
    settings = Settings()
    apply_language(settings)
    categories = [c for c in settings.categories if c not in engine.NEVER_AUTO]
    c = engine.Collector(exclusions=settings.exclusions)
    engine.run_collectors(c, categories, settings.days, settings.temp_days,
                          downloads_days=settings.downloads_days)
    journal = engine.Journal(log_location(), dry_run=False, mode="AUTO")
    try:
        engine.clean(c.targets, journal)
    finally:
        journal.close()
    return 0


def self_command() -> str:
    """Командная строка для Планировщика: этот же .exe/скрипт с ключом --auto."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --auto'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    return f'"{exe}" "{Path(__file__).resolve()}" --auto'


SCHEDULES = {
    "daily": ["/SC", "DAILY"],
    "weekly": ["/SC", "WEEKLY", "/D", "SUN"],
    "monthly": ["/SC", "MONTHLY", "/D", "1"],
}


def _schtasks(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks"] + args, capture_output=True, text=True,
                          encoding="oem", errors="replace",
                          creationflags=0x08000000)


def schedule_exists() -> bool:
    try:
        return _schtasks(["/Query", "/TN", TASK_NAME]).returncode == 0
    except OSError:
        return False


def schedule_command(freq: str) -> list[str]:
    """Аргументы schtasks для выбранной частоты (вынесено отдельно ради тестов)."""
    if freq == "off":
        return ["/Delete", "/TN", TASK_NAME, "/F"]
    args = ["/Create", "/TN", TASK_NAME, "/TR", self_command(), "/ST", "12:00", "/F"]
    args += SCHEDULES[freq]
    if engine.is_admin():
        args += ["/RL", "HIGHEST"]
    return args


def set_schedule(freq: str) -> tuple[bool, str]:
    """Создаёт, меняет или удаляет задание автоочистки."""
    if freq == "off" and not schedule_exists():
        return True, ""
    try:
        r = _schtasks(schedule_command(freq))
    except OSError as e:
        return False, str(e)
    return r.returncode == 0, (r.stderr or r.stdout).strip()


# ---------------------------------------------------------------------------
# Фоновые задачи
# ---------------------------------------------------------------------------

class ScanWorker(QThread):
    """Сканирование выбранных категорий. Ничего не удаляет."""

    status = pyqtSignal(str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, categories: list[str], days: float, temp_days: float,
                 downloads_days: float, extra_paths: list[Path], exclusions: list[str]):
        super().__init__()
        self.categories = categories
        self.days = days
        self.temp_days = temp_days
        self.downloads_days = downloads_days
        self.extra_paths = extra_paths
        self.exclusions = exclusions
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            c = engine.Collector(exclusions=self.exclusions, cancel_event=self.cancel_event)
            engine.run_collectors(c, self.categories, self.days, self.temp_days,
                                  status=self.status.emit,
                                  downloads_days=self.downloads_days)

            if self.extra_paths:
                self.status.emit(tr("Пользовательские папки…"))
                before = len(c.targets)
                engine.collect_old_junk(c, self.extra_paths, self.days,
                                        engine.JUNK_EXTENSIONS)
                for t in c.targets[before:]:
                    t.category = "custom"

            rb_size = rb_files = 0
            if "recyclebin" in self.categories:
                self.status.emit(tr("Корзина…"))
                rb_size, rb_files, _ = engine.recyclebin_stats()

            self.status.emit(tr("Ищу крупные системные файлы…"))
            hints = engine.system_hints()

            self.done.emit({
                "targets": c.targets,
                "skipped": c.skipped,
                "excluded": c.excluded,
                "rb_size": rb_size,
                "rb_files": rb_files,
                "hints": hints,
                "busy": engine.busy_programs(self.categories),
            })
        except engine.ScanCancelled:
            self.done.emit(None)
        except Exception as e:  # noqa: BLE001 — GUI не должен падать молча
            self.failed.emit(f"{type(e).__name__}: {e}")


class DeleteWorker(QThread):
    """Реальное удаление (или перемещение в корзину) отмеченных объектов."""

    progress = pyqtSignal(int, int, str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, targets: list, empty_bin: bool, recycle: bool, log_path: Path):
        super().__init__()
        self.targets = targets
        self.empty_bin = empty_bin
        self.recycle = recycle
        self.log_path = log_path
        self.cancel_event = threading.Event()

    def run(self) -> None:
        journal = None
        try:
            journal = engine.Journal(self.log_path, dry_run=False,
                                     mode="RECYCLE" if self.recycle else "")
            stats = engine.clean(self.targets, journal, self.empty_bin, self.recycle,
                                 self.cancel_event, self.progress.emit)
            self.done.emit(stats)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")
        finally:
            if journal:
                journal.close()


class AnalyzeWorker(QThread):
    """Анализ занятого места (только чтение)."""

    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, root: Path):
        super().__init__()
        self.root = root

    def run(self) -> None:
        try:
            self.done.emit(engine.analyze_data(self.root, depth=2, top=20))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")


class DuplicatesWorker(QThread):
    """Поиск одинаковых файлов (только чтение)."""

    status = pyqtSignal(str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, root: Path, min_size: int):
        super().__init__()
        self.root = root
        self.min_size = min_size
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            groups = engine.find_duplicates(self.root, self.min_size, self.cancel_event,
                                            self.status.emit)
            self.done.emit(None if self.cancel_event.is_set() else groups)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}")


class UpdateWorker(QThread):
    """Тихая проверка новой версии на GitHub. Ошибки сети игнорируются."""

    found = pyqtSignal(str, str)

    def run(self) -> None:
        if not UPDATE_REPO:
            return
        url = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "DiskCleaner",
                                                       "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.load(resp)
        except Exception:  # noqa: BLE001
            return
        tag = str(data.get("tag_name", "")).lstrip("vV")
        if tag and version_tuple(tag) > version_tuple(engine.__version__):
            self.found.emit(tag, str(data.get("html_url", "")))


def version_tuple(v: str) -> tuple[int, ...]:
    out = []
    for part in v.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


# ---------------------------------------------------------------------------
# Главное окно
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.setWindowTitle(tr("Очистка диска C:  —  версия {v}", v=engine.__version__))
        self.resize(1150, 760)
        icon = resource_dir() / "cleanup_icon.ico"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))

        self.scan_worker: ScanWorker | None = None
        self.delete_worker: DeleteWorker | None = None
        self.analyze_worker: AnalyzeWorker | None = None
        self.dup_worker: DuplicatesWorker | None = None
        self.update_worker: UpdateWorker | None = None
        self._updating_checks = False        # защита от рекурсии в itemChanged
        self.extra_paths: list[Path] = [Path(p) for p in settings.extra_paths]
        self.log_path = log_location()

        tabs = QTabWidget()
        tabs.addTab(self._build_cleanup_tab(), tr("Очистка"))
        tabs.addTab(self._build_analyze_tab(), tr("Анализ диска"))
        tabs.addTab(self._build_duplicates_tab(), tr("Дубликаты"))
        tabs.addTab(self._build_settings_tab(), tr("Настройки"))
        self.setCentralWidget(tabs)

        self.setStatusBar(QStatusBar())
        self.update_label = QLabel()
        self.update_label.setOpenExternalLinks(True)
        self.statusBar().addPermanentWidget(self.update_label)
        self._refresh_status()

        if UPDATE_REPO and settings.check_updates:
            self.update_worker = UpdateWorker()
            self.update_worker.found.connect(self._update_found)
            self.update_worker.start()

    # -- вкладка «Очистка» ---------------------------------------------------

    def _build_cleanup_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        params = QHBoxLayout()

        cat_box = QGroupBox(tr("Что искать"))
        cat_layout = QGridLayout(cat_box)
        self.category_boxes: dict[str, QCheckBox] = {}
        chosen = set(self.settings.categories)
        half = (len(engine.CATEGORIES) + 1) // 2
        for i, cat in enumerate(engine.CATEGORIES):
            cb = QCheckBox(engine.cat_title(cat))
            cb.setToolTip(tr(CATEGORY_HINTS.get(cat, "")))
            cb.setChecked(cat in chosen)
            cb.toggled.connect(self._save_categories)
            self.category_boxes[cat] = cb
            cat_layout.addWidget(cb, i % half, i // half)
        params.addWidget(cat_box, 3)

        opt_box = QGroupBox(tr("Параметры"))
        opt_layout = QVBoxLayout(opt_box)

        def spin_row(label: str, value: int, maximum: int, tip: str = "") -> QSpinBox:
            row = QHBoxLayout()
            row.addWidget(QLabel(label))
            spin = QSpinBox()
            spin.setRange(0, maximum)
            spin.setValue(value)
            spin.setSuffix(tr(" дн."))
            spin.setToolTip(tip)
            row.addWidget(spin)
            row.addStretch()
            opt_layout.addLayout(row)
            return spin

        self.days_spin = spin_row(tr("Мусорные файлы старше:"), self.settings.days, 3650)
        self.temp_days_spin = spin_row(
            tr("Не трогать в %TEMP% свежее:"), self.settings.temp_days, 365,
            tr("Защита от удаления файлов, с которыми прямо сейчас работают программы"))
        self.downloads_days_spin = spin_row(
            tr("Установщики в «Загрузках» старше:"), self.settings.downloads_days, 3650)
        self.days_spin.valueChanged.connect(lambda v: setattr(self.settings, "days", v))
        self.temp_days_spin.valueChanged.connect(lambda v: setattr(self.settings, "temp_days", v))
        self.downloads_days_spin.valueChanged.connect(
            lambda v: setattr(self.settings, "downloads_days", v))

        self.recycle_box = QCheckBox(tr("Удалять в корзину (можно восстановить)"))
        self.recycle_box.setToolTip(tr(
            "Объекты перемещаются в корзину. Это медленнее, и место освободится "
            "только после очистки корзины — зато ошибку можно исправить."))
        self.recycle_box.setChecked(self.settings.recycle)
        self.recycle_box.toggled.connect(lambda v: setattr(self.settings, "recycle", v))
        opt_layout.addWidget(self.recycle_box)

        row = QHBoxLayout()
        self.extra_label = QLabel()
        self.extra_label.setWordWrap(True)
        btn_add = QPushButton(tr("Добавить…"))
        btn_add.clicked.connect(self._add_extra_path)
        btn_clear = QPushButton(tr("Сбросить"))
        btn_clear.clicked.connect(self._clear_extra_paths)
        row.addWidget(self.extra_label, 1)
        row.addWidget(btn_add)
        row.addWidget(btn_clear)
        opt_layout.addLayout(row)
        opt_layout.addStretch()
        self._show_extra_paths()
        params.addWidget(opt_box, 2)
        layout.addLayout(params)

        actions = QHBoxLayout()
        self.btn_scan = QPushButton()
        self.btn_scan.clicked.connect(self._scan_clicked)
        actions.addWidget(self.btn_scan)

        self.btn_delete = QPushButton()
        self.btn_delete.setEnabled(False)
        self.btn_delete.clicked.connect(self._delete_clicked)
        actions.addWidget(self.btn_delete)
        self._set_scan_button(running=False)
        self._set_delete_button(running=False)

        btn_plan = QPushButton(tr("Сохранить план"))
        btn_plan.clicked.connect(self.save_plan)
        actions.addWidget(btn_plan)

        btn_log = QPushButton(tr("Открыть журнал"))
        btn_log.clicked.connect(lambda: self._open_in_shell(self.log_path))
        actions.addWidget(btn_log)
        actions.addStretch()

        if not engine.is_admin():
            btn_admin = QPushButton("  " + tr("Запустить от администратора"))
            btn_admin.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_VistaShield))
            btn_admin.setToolTip(tr("Без прав администратора не чистятся C:\\Windows\\Temp, "
                                    "Prefetch, кэш обновлений и системные дампы"))
            btn_admin.clicked.connect(self._restart_as_admin)
            actions.addWidget(btn_admin)

        btn_about = QPushButton(tr("О программе"))
        btn_about.clicked.connect(self._about)
        actions.addWidget(btn_about)
        layout.addLayout(actions)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("Объект"), tr("Размер"), tr("Комментарий")])
        self.tree.setColumnWidth(0, 660)
        self.tree.setColumnWidth(1, 110)
        self.tree.header().setStretchLastSection(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        layout.addWidget(self.tree, 1)

        bottom = QHBoxLayout()
        self.total_label = QLabel(tr("Отмечено: {size}  ({n} объектов)",
                                     size=engine.human(0), n=0))
        font = self.total_label.font()
        font.setPointSize(font.pointSize() + 2)
        font.setBold(True)
        self.total_label.setFont(font)
        bottom.addWidget(self.total_label)
        bottom.addStretch()
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setMinimumWidth(340)
        bottom.addWidget(self.progress)
        layout.addLayout(bottom)

        self.hint_label = QLabel(tr("Нажмите «Сканировать». Ничего не удаляется, "
                                    "пока вы не подтвердите удаление."))
        self.hint_label.setStyleSheet("color: palette(mid);")
        layout.addWidget(self.hint_label)
        return page

    def _set_scan_button(self, running: bool) -> None:
        if running:
            self.btn_scan.setText("  " + tr("Отмена"))
            self.btn_scan.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserStop))
        else:
            self.btn_scan.setText("  " + tr("Сканировать"))
            self.btn_scan.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload))

    def _set_delete_button(self, running: bool) -> None:
        if running:
            self.btn_delete.setText("  " + tr("Остановить"))
            self.btn_delete.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaStop))
        else:
            self.btn_delete.setText("  " + tr("Удалить отмеченное"))
            self.btn_delete.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon))

    def _save_categories(self) -> None:
        self.settings.categories = [c for c, cb in self.category_boxes.items() if cb.isChecked()]

    # -- вкладка «Анализ диска» ----------------------------------------------

    def _build_analyze_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Папка или диск:")))
        self.analyze_path = QComboBox()
        self.analyze_path.setEditable(True)
        self.analyze_path.addItem(str(engine.USERPROFILE or engine.SYSTEM_DRIVE))
        for drive, _total, _free in engine.drives_info():
            self.analyze_path.addItem(drive)
        row.addWidget(self.analyze_path, 1)
        btn_browse = QPushButton(tr("Обзор…"))
        btn_browse.clicked.connect(self._browse_analyze)
        row.addWidget(btn_browse)
        self.btn_analyze = QPushButton("  " + tr("Анализировать"))
        self.btn_analyze.setIcon(self.style().standardIcon(
            QStyle.StandardPixmap.SP_FileDialogContentsView))
        self.btn_analyze.clicked.connect(self.start_analyze)
        row.addWidget(self.btn_analyze)
        layout.addLayout(row)

        self.analyze_summary = QLabel(tr("Показывает, чем занято место. Ничего не удаляет."))
        layout.addWidget(self.analyze_summary)

        self.analyze_tree = QTreeWidget()
        self.analyze_tree.setHeaderLabels([tr("Объект"), tr("Размер"), tr("Что это")])
        self.analyze_tree.setColumnWidth(0, 560)
        self.analyze_tree.setColumnWidth(1, 110)
        self.analyze_tree.setUniformRowHeights(True)
        self.analyze_tree.setAlternatingRowColors(True)
        self.analyze_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.analyze_tree.customContextMenuRequested.connect(
            lambda pos: self._path_menu(self.analyze_tree, pos))
        layout.addWidget(self.analyze_tree, 1)

        self.analyze_progress = QProgressBar()
        self.analyze_progress.setRange(0, 0)
        self.analyze_progress.setVisible(False)
        layout.addWidget(self.analyze_progress)
        return page

    # -- вкладка «Дубликаты» -------------------------------------------------

    def _build_duplicates_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Папка:")))
        downloads = engine.downloads_folder()
        self.dup_path = QLineEdit(str(downloads or engine.USERPROFILE or ""))
        row.addWidget(self.dup_path, 1)
        btn_browse = QPushButton(tr("Обзор…"))
        btn_browse.clicked.connect(self._browse_duplicates)
        row.addWidget(btn_browse)
        row.addWidget(QLabel(tr("не меньше")))
        self.dup_min = QSpinBox()
        self.dup_min.setRange(0, 100000)
        self.dup_min.setValue(1)
        self.dup_min.setSuffix(tr(" МБ"))
        row.addWidget(self.dup_min)
        self.btn_dup = QPushButton()
        self.btn_dup.clicked.connect(self._dup_clicked)
        row.addWidget(self.btn_dup)
        self._set_dup_button(running=False)
        layout.addLayout(row)

        self.dup_summary = QLabel(tr("Ищет одинаковые по содержимому файлы. Ничего не "
                                     "удаляется без вашего выбора."))
        layout.addWidget(self.dup_summary)

        self.dup_tree = QTreeWidget()
        self.dup_tree.setHeaderLabels([tr("Файл"), tr("Размер"), tr("Изменён")])
        self.dup_tree.setColumnWidth(0, 700)
        self.dup_tree.setColumnWidth(1, 110)
        self.dup_tree.setUniformRowHeights(True)
        self.dup_tree.setAlternatingRowColors(True)
        self.dup_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.dup_tree.customContextMenuRequested.connect(
            lambda pos: self._path_menu(self.dup_tree, pos))
        layout.addWidget(self.dup_tree, 1)

        row = QHBoxLayout()
        btn_mark = QPushButton(tr("Отметить все копии, кроме самой старой"))
        btn_mark.clicked.connect(self._dup_mark_copies)
        row.addWidget(btn_mark)
        btn_unmark = QPushButton(tr("Снять отметки"))
        btn_unmark.clicked.connect(lambda: self._dup_set_all(Qt.CheckState.Unchecked))
        row.addWidget(btn_unmark)
        row.addStretch()
        btn_recycle = QPushButton("  " + tr("Отмеченное — в корзину"))
        btn_recycle.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon))
        btn_recycle.clicked.connect(self._dup_recycle)
        row.addWidget(btn_recycle)
        layout.addLayout(row)

        self.dup_progress = QProgressBar()
        self.dup_progress.setRange(0, 0)
        self.dup_progress.setVisible(False)
        layout.addWidget(self.dup_progress)
        return page

    def _set_dup_button(self, running: bool) -> None:
        self.btn_dup.setText("  " + (tr("Отмена") if running else tr("Найти дубликаты")))
        self.btn_dup.setIcon(self.style().standardIcon(
            QStyle.StandardPixmap.SP_BrowserStop if running
            else QStyle.StandardPixmap.SP_FileDialogDetailedView))

    # -- вкладка «Настройки» -------------------------------------------------

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        excl_box = QGroupBox(tr("Исключения — эти папки и файлы никогда не удаляются"))
        excl_layout = QHBoxLayout(excl_box)
        self.excl_list = QListWidget()
        self.excl_list.addItems(self.settings.exclusions)
        excl_layout.addWidget(self.excl_list, 1)
        col = QVBoxLayout()
        btn = QPushButton(tr("Добавить папку…"))
        btn.clicked.connect(self._add_exclusion_dialog)
        col.addWidget(btn)
        btn = QPushButton(tr("Удалить"))
        btn.clicked.connect(self._remove_exclusion)
        col.addWidget(btn)
        col.addStretch()
        excl_layout.addLayout(col)
        layout.addWidget(excl_box, 1)

        sched_box = QGroupBox(tr("Автоочистка по расписанию"))
        sched_layout = QVBoxLayout(sched_box)
        note = QLabel(tr(
            "Через Планировщик заданий Windows, без окна. Чистятся категории, отмеченные "
            "на вкладке «Очистка», кроме корзины и «Загрузок». Результат — в журнале."))
        note.setWordWrap(True)
        sched_layout.addWidget(note)
        row = QHBoxLayout()
        self.sched_combo = QComboBox()
        for key, label in (("off", "Выключена"), ("daily", "Каждый день"),
                           ("weekly", "Каждое воскресенье"),
                           ("monthly", "1-го числа каждого месяца")):
            self.sched_combo.addItem(tr(label), key)
        row.addWidget(self.sched_combo)
        btn = QPushButton(tr("Применить"))
        btn.clicked.connect(self._apply_schedule)
        row.addWidget(btn)
        self.sched_status = QLabel()
        row.addWidget(self.sched_status, 1)
        sched_layout.addLayout(row)
        layout.addWidget(sched_box)
        self._refresh_schedule_status()

        other_box = QGroupBox(tr("Прочее"))
        other = QVBoxLayout(other_box)
        row = QHBoxLayout()
        row.addWidget(QLabel("Язык / Language:"))
        self.lang_combo = QComboBox()
        for key, label in (("auto", tr("Как в Windows")), ("ru", "Русский"), ("en", "English")):
            self.lang_combo.addItem(label, key)
        self.lang_combo.setCurrentIndex(max(0, self.lang_combo.findData(self.settings.language)))
        self.lang_combo.currentIndexChanged.connect(self._language_changed)
        row.addWidget(self.lang_combo)
        row.addStretch()
        other.addLayout(row)

        self.updates_box = QCheckBox(tr("Проверять обновления при запуске"))
        self.updates_box.setChecked(self.settings.check_updates)
        self.updates_box.toggled.connect(lambda v: setattr(self.settings, "check_updates", v))
        if not UPDATE_REPO:
            self.updates_box.setEnabled(False)
            self.updates_box.setToolTip(tr("Адрес репозитория не задан в этой сборке"))
        other.addWidget(self.updates_box)
        layout.addWidget(other_box)
        return page

    # -- сканирование --------------------------------------------------------

    def _scan_clicked(self) -> None:
        if self.scan_worker and self.scan_worker.isRunning():
            self.scan_worker.cancel_event.set()
            self.hint_label.setText(tr("Останавливаю…"))
            return
        self.start_scan()

    def start_scan(self) -> None:
        categories = [c for c, cb in self.category_boxes.items() if cb.isChecked()]
        if not categories and not self.extra_paths:
            QMessageBox.information(self, tr("Нечего искать"),
                                    tr("Отметьте хотя бы одну категорию."))
            return

        self.tree.clear()
        self._set_scan_button(running=True)
        self.btn_delete.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)

        self.scan_worker = ScanWorker(categories, self.days_spin.value(),
                                      self.temp_days_spin.value(),
                                      self.downloads_days_spin.value(),
                                      self.extra_paths, self.settings.exclusions)
        self.scan_worker.status.connect(self.hint_label.setText)
        self.scan_worker.done.connect(self._scan_done)
        self.scan_worker.failed.connect(self._worker_failed)
        self.scan_worker.start()

    def _scan_done(self, result: dict | None) -> None:
        self.progress.setVisible(False)
        self._set_scan_button(running=False)
        if result is None:
            self.hint_label.setText(tr("Сканирование отменено."))
            self._update_total()
            return
        self._fill_tree(result)
        self._update_total()
        self.btn_delete.setEnabled(bool(result["targets"]) or bool(result["rb_size"]))

        note = tr("Найдено объектов: {n}", n=len(result["targets"]))
        if result["skipped"]:
            note += " | " + tr("пропущено по правам или правилам безопасности: {n}",
                               n=len(result["skipped"]))
        if result.get("excluded"):
            note += " | " + tr("по вашим исключениям: {n}", n=result["excluded"])
        if result.get("busy"):
            note += " | " + tr("запущены: {list} — закройте их, чтобы удалилось больше",
                               list=", ".join(result["busy"]))
        self.hint_label.setText(note)

    def _fill_tree(self, result: dict) -> None:
        self._updating_checks = True
        self.tree.clear()

        by_cat: dict[str, list] = {}
        for t in result["targets"]:
            by_cat.setdefault(t.category, []).append(t)

        for cat in engine.CATEGORIES + ["custom"]:
            if cat == "recyclebin":
                if result["rb_size"]:
                    item = QTreeWidgetItem(self.tree, [
                        f"{engine.cat_title('recyclebin')}  "
                        + tr("(файлов: {n})", n=result["rb_files"]),
                        engine.human(result["rb_size"]),
                        tr("очищается системным API, восстановить нельзя"),
                    ])
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(0, Qt.CheckState.Unchecked)
                    item.setData(0, ROLE_KIND, "recyclebin")
                    item.setData(0, ROLE_SIZE, result["rb_size"])
                    item.setForeground(0, QColor("#e0a030"))
                continue

            items = by_cat.get(cat)
            if not items:
                continue
            items.sort(key=lambda t: t.size, reverse=True)
            size = sum(t.size for t in items)
            files = sum(t.files for t in items)
            state = (Qt.CheckState.Unchecked if cat in engine.UNCHECKED_BY_DEFAULT
                     else Qt.CheckState.Checked)

            parent = QTreeWidgetItem(self.tree, [
                f"{engine.cat_title(cat)}  "
                + tr("(объектов: {n}, файлов: {files})", n=len(items), files=files),
                engine.human(size),
                tr(CATEGORY_HINTS.get(cat, "")),
            ])
            parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            parent.setCheckState(0, state)
            parent.setData(0, ROLE_KIND, "category")
            parent.setData(0, ROLE_SIZE, size)
            bold = parent.font(0)
            bold.setBold(True)
            parent.setFont(0, bold)
            if cat in engine.UNCHECKED_BY_DEFAULT:
                parent.setForeground(0, QColor("#e0a030"))

            for t in items[:ROWS_PER_CATEGORY]:
                child = QTreeWidgetItem(parent, [str(t.path), engine.human(t.size), t.note])
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, state)
                child.setData(0, ROLE_KIND, "target")
                child.setData(0, ROLE_TARGETS, [t])
                child.setData(0, ROLE_SIZE, t.size)

            rest = items[ROWS_PER_CATEGORY:]
            if rest:
                rest_size = sum(t.size for t in rest)
                child = QTreeWidgetItem(parent, [
                    tr("… ещё {n} объект(ов) — свёрнуто для скорости", n=len(rest)),
                    engine.human(rest_size), "",
                ])
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, state)
                child.setData(0, ROLE_KIND, "group")
                child.setData(0, ROLE_TARGETS, rest)
                child.setData(0, ROLE_SIZE, rest_size)

            if cat in engine.UNCHECKED_BY_DEFAULT:
                parent.setExpanded(True)

        hints = result.get("hints") or []
        if hints:
            section = QTreeWidgetItem(self.tree, [
                tr("Можно освободить вручную (программа это не удаляет)"), "",
                tr("безопасно удаляется только штатными средствами Windows")])
            section.setData(0, ROLE_KIND, "hints")
            font = section.font(0)
            font.setItalic(True)
            section.setFont(0, font)
            section.setForeground(0, QColor("#8ab4f8"))
            for size, what, how in hints:
                QTreeWidgetItem(section, [what, engine.human(size) if size else "", how])

        if self.tree.topLevelItemCount():
            self.tree.expandItem(self.tree.topLevelItem(0))
        self._updating_checks = False

    # -- отметки и итог ------------------------------------------------------

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        """Родитель переключает детей; итог пересчитывается всегда."""
        if self._updating_checks or column != 0:
            return
        self._updating_checks = True
        if item.data(0, ROLE_KIND) == "category":
            state = item.checkState(0)
            if state != Qt.CheckState.PartiallyChecked:
                for i in range(item.childCount()):
                    item.child(i).setCheckState(0, state)
        elif item.parent() is not None:
            parent = item.parent()
            states = {parent.child(i).checkState(0) for i in range(parent.childCount())}
            if states == {Qt.CheckState.Checked}:
                parent.setCheckState(0, Qt.CheckState.Checked)
            elif states == {Qt.CheckState.Unchecked}:
                parent.setCheckState(0, Qt.CheckState.Unchecked)
            else:
                parent.setCheckState(0, Qt.CheckState.PartiallyChecked)
        self._updating_checks = False
        self._update_total()

    def _checked_targets(self) -> tuple[list, bool]:
        """Отмеченные объекты и флаг «чистить корзину»."""
        targets: list = []
        empty_bin = False
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            kind = top.data(0, ROLE_KIND)
            if kind == "recyclebin":
                empty_bin = top.checkState(0) == Qt.CheckState.Checked
                continue
            if kind != "category":
                continue
            for j in range(top.childCount()):
                child = top.child(j)
                if child.checkState(0) == Qt.CheckState.Checked:
                    targets.extend(child.data(0, ROLE_TARGETS) or [])
        return targets, empty_bin

    def _update_total(self) -> None:
        targets, empty_bin = self._checked_targets()
        total = sum(t.size for t in targets)
        if empty_bin:
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                if top.data(0, ROLE_KIND) == "recyclebin":
                    total += top.data(0, ROLE_SIZE) or 0
        count = len(targets) + (1 if empty_bin else 0)
        self.total_label.setText(tr("Отмечено: {size}  ({n} объектов)",
                                    size=engine.human(total), n=count))

    # -- удаление ------------------------------------------------------------

    def _delete_clicked(self) -> None:
        if self.delete_worker and self.delete_worker.isRunning():
            self.delete_worker.cancel_event.set()
            self.hint_label.setText(tr("Останавливаю после текущего объекта…"))
            return
        self.start_delete()

    def start_delete(self) -> None:
        targets, empty_bin = self._checked_targets()
        if not targets and not empty_bin:
            QMessageBox.information(self, tr("Ничего не отмечено"),
                                    tr("Отметьте объекты, которые нужно удалить."))
            return

        recycle = self.recycle_box.isChecked()
        total = sum(t.size for t in targets)
        text = tr("Будет удалено {n} объектов на {size}.", n=len(targets),
                  size=engine.human(total)) + "\n\n"
        text += (tr("Объекты будут перемещены в корзину — их можно восстановить.") if recycle
                 else tr("Файлы удаляются НЕ в корзину — восстановить их будет нельзя."))
        if empty_bin:
            text += "\n\n" + tr("Также будет очищена корзина.")
        own = [t for t in targets if t.category in engine.UNCHECKED_BY_DEFAULT]
        if own:
            text += "\n\n" + tr("Среди них ваши файлы из «Загрузок»: {n} шт.", n=len(own))

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(tr("Подтверждение удаления"))
        box.setText(text)
        box.setInformativeText(tr("Все удалённые пути будут записаны в {name}",
                                  name=self.log_path.name))
        yes = box.addButton(tr("Удалить"), QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(tr("Отмена"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)          # по умолчанию — отмена
        box.exec()
        if box.clickedButton() is not yes:
            return

        self.btn_scan.setEnabled(False)
        self._set_delete_button(running=True)
        self.progress.setRange(0, max(len(targets), 1))
        self.progress.setValue(0)
        self.progress.setVisible(True)

        self.delete_worker = DeleteWorker(targets, empty_bin, recycle, self.log_path)
        self.delete_worker.progress.connect(self._delete_progress)
        self.delete_worker.done.connect(self._delete_done)
        self.delete_worker.failed.connect(self._worker_failed)
        self.delete_worker.start()

    def _delete_progress(self, done: int, total: int, path: str) -> None:
        self.progress.setValue(done)
        self.hint_label.setText(f"[{done}/{total}] {path}")

    def _delete_done(self, stats: dict) -> None:
        recycle = self.delete_worker.recycle if self.delete_worker else False
        stopped = bool(self.delete_worker and self.delete_worker.cancel_event.is_set())
        self.progress.setVisible(False)
        self.btn_scan.setEnabled(True)
        self._set_delete_button(running=False)
        self.btn_delete.setEnabled(False)
        self.tree.clear()
        self._update_total()
        self._refresh_status()

        freed = sum(s["freed"] for s in stats.values())
        files = sum(s["files"] for s in stats.values())
        errors = sum(s["errors"] for s in stats.values())

        head = (tr("Перемещено в корзину: {size}", size=engine.human(freed)) if recycle
                else tr("Освобождено: {size}", size=engine.human(freed)))
        lines = [head, tr("Удалено файлов: {n}", n=files), ""]
        if stopped:
            lines.insert(0, tr("Удаление остановлено пользователем."))
        for cat, s in sorted(stats.items(), key=lambda kv: kv[1]["freed"], reverse=True):
            if s["freed"] or s["errors"]:
                line = f"  {engine.cat_title(cat)}: {engine.human(s['freed'])}"
                if s["errors"]:
                    line += " " + tr("(пропущено: {n})", n=s["errors"])
                lines.append(line)
        if errors:
            lines += ["", tr("Пропущено из-за занятости или прав доступа: {n}.", n=errors),
                      tr("Это нормально: часть файлов держат работающие программы.")]

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(tr("Очистка завершена"))
        box.setText("\n".join(lines))
        box.setDetailedText(tr("Полный список удалённого: {path}", path=self.log_path))
        box.exec()
        self.hint_label.setText(head)

    def save_plan(self) -> None:
        """Записывает отмеченное в журнал как план, ничего не удаляя."""
        targets, empty_bin = self._checked_targets()
        if not targets and not empty_bin:
            QMessageBox.information(self, tr("Пусто"),
                                    tr("Сначала отсканируйте и отметьте объекты."))
            return
        path, _ = QFileDialog.getSaveFileName(self, tr("Сохранить план"), "cleanup_plan.txt",
                                              tr("Текстовые файлы (*.txt)"))
        if not path:
            return
        journal = engine.Journal(Path(path), dry_run=True)
        for t in targets:
            journal.write(f"PLAN\t{t.category}\t{t.size}\t{t.path}")
        if empty_bin:
            journal.write("PLAN\trecyclebin\t-\t$Recycle.Bin")
        journal.close()
        self.hint_label.setText(tr("План сохранён: {path}", path=path))

    # -- анализ --------------------------------------------------------------

    def start_analyze(self) -> None:
        root = Path(self.analyze_path.currentText().strip())
        if not root.is_dir():
            QMessageBox.warning(self, tr("Папка не найдена"),
                                tr("Нет такой папки:\n{path}", path=root))
            return
        self.analyze_tree.clear()
        self.btn_analyze.setEnabled(False)
        self.analyze_progress.setVisible(True)
        self.analyze_summary.setText(tr("Сканирую {path} … это может занять пару минут",
                                        path=root))

        self.analyze_worker = AnalyzeWorker(root)
        self.analyze_worker.done.connect(self._analyze_done)
        self.analyze_worker.failed.connect(self._worker_failed)
        self.analyze_worker.start()

    def _analyze_done(self, data: dict) -> None:
        self.analyze_progress.setVisible(False)
        self.btn_analyze.setEnabled(True)
        root = data["root"]

        summary = tr("{path} — занято {size}, файлов: {files}, время: {sec:.1f} с",
                     path=root, size=engine.human(data["total"]), files=data["files"],
                     sec=data["elapsed"])
        if data["cloud"]:
            summary += " | " + tr("в облаке (место не занимают): {size}",
                                  size=engine.human(data["cloud"]))
        self.analyze_summary.setText(summary)

        def section(title: str) -> QTreeWidgetItem:
            item = QTreeWidgetItem(self.analyze_tree, [title, "", ""])
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            return item

        total = data["total"] or 1
        folders = section(tr("Крупнейшие папки"))
        for size, path, subs in data["folders"]:
            node = QTreeWidgetItem(folders, [path.name, engine.human(size),
                                             tr("{p:.1f}% от общего", p=size / total * 100)])
            node.setData(0, ROLE_TARGETS, str(path))
            for sub_size, sub in subs:
                leaf = QTreeWidgetItem(node, [sub.name, engine.human(sub_size), ""])
                leaf.setData(0, ROLE_TARGETS, str(sub))
        folders.setExpanded(True)

        if data["build"]:
            build = section(tr("Каталоги сборки — пересоздаются сборкой"))
            for size, key in data["build"][:20]:
                node = QTreeWidgetItem(build, [engine._rel(key, root), engine.human(size),
                                               "target → cargo clean, node_modules → npm ci"])
                node.setData(0, ROLE_TARGETS, key)
            build.setExpanded(True)

        if data["known"]:
            known = section(tr("Известные кэши"))
            for size, rel, what, how in data["known"]:
                node = QTreeWidgetItem(known, [rel, engine.human(size), f"{what} → {how}"])
                node.setData(0, ROLE_TARGETS, str(root / rel))
            known.setExpanded(True)

        files = section(tr("Крупнейшие файлы"))
        for size, path in data["largest"]:
            node = QTreeWidgetItem(files, [engine._rel(path, root), engine.human(size), ""])
            node.setData(0, ROLE_TARGETS, str(path))

    # -- дубликаты -----------------------------------------------------------

    def _dup_clicked(self) -> None:
        if self.dup_worker and self.dup_worker.isRunning():
            self.dup_worker.cancel_event.set()
            return
        root = Path(self.dup_path.text().strip())
        if not root.is_dir():
            QMessageBox.warning(self, tr("Папка не найдена"),
                                tr("Нет такой папки:\n{path}", path=root))
            return
        self.dup_tree.clear()
        self._set_dup_button(running=True)
        self.dup_progress.setVisible(True)
        self.dup_worker = DuplicatesWorker(root, self.dup_min.value() * 1024 * 1024)
        self.dup_worker.status.connect(self.dup_summary.setText)
        self.dup_worker.done.connect(self._dup_done)
        self.dup_worker.failed.connect(self._worker_failed)
        self.dup_worker.start()

    def _dup_done(self, groups) -> None:
        self._set_dup_button(running=False)
        self.dup_progress.setVisible(False)
        if groups is None:
            self.dup_summary.setText(tr("Поиск отменён."))
            return
        wasted = sum(size * (len(paths) - 1) for size, paths in groups)
        self.dup_summary.setText(tr("Найдено групп: {n}, лишнее место: {size}",
                                    n=len(groups), size=engine.human(wasted)))
        for size, paths in groups[:1000]:
            parent = QTreeWidgetItem(self.dup_tree, [
                tr("{n} одинаковых файла: {name}", n=len(paths), name=Path(paths[0]).name),
                engine.human(size * (len(paths) - 1)), tr("лишнее место")])
            font = parent.font(0)
            font.setBold(True)
            parent.setFont(0, font)
            for p in sorted(paths, key=_mtime):
                child = QTreeWidgetItem(parent, [p, engine.human(size),
                                                 time.strftime("%Y-%m-%d %H:%M",
                                                               time.localtime(_mtime(p)))])
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Unchecked)
                child.setData(0, ROLE_TARGETS, p)
            parent.setExpanded(True)

    def _dup_children(self):
        for i in range(self.dup_tree.topLevelItemCount()):
            parent = self.dup_tree.topLevelItem(i)
            for j in range(parent.childCount()):
                yield parent, j, parent.child(j)

    def _dup_mark_copies(self) -> None:
        """Оставляем самую старую копию (оригинал), остальные отмечаем."""
        for _parent, j, child in self._dup_children():
            child.setCheckState(0, Qt.CheckState.Unchecked if j == 0 else Qt.CheckState.Checked)

    def _dup_set_all(self, state) -> None:
        for _, _, child in self._dup_children():
            child.setCheckState(0, state)

    def _dup_recycle(self) -> None:
        chosen = [(parent, child) for parent, _, child in self._dup_children()
                  if child.checkState(0) == Qt.CheckState.Checked]
        if not chosen:
            QMessageBox.information(self, tr("Ничего не отмечено"),
                                    tr("Отметьте копии, которые нужно убрать."))
            return
        # нельзя убрать ВСЕ копии одного файла
        for i in range(self.dup_tree.topLevelItemCount()):
            parent = self.dup_tree.topLevelItem(i)
            if parent.childCount() and all(parent.child(j).checkState(0) == Qt.CheckState.Checked
                                           for j in range(parent.childCount())):
                QMessageBox.warning(
                    self, tr("Так нельзя"),
                    tr("В группе «{name}» отмечены все копии — оставьте хотя бы одну.",
                       name=Path(parent.child(0).text(0)).name))
                return
        answer = QMessageBox.question(
            self, tr("Переместить в корзину"),
            tr("Переместить в корзину отмеченные файлы: {n} шт.?", n=len(chosen)))
        if answer != QMessageBox.StandardButton.Yes:
            return
        journal = engine.Journal(self.log_path, dry_run=False, mode="DUPLICATES")
        failed = 0
        try:
            for parent, child in chosen:
                path = Path(child.data(0, ROLE_TARGETS))
                size = _size(path)
                ok, err = engine.send_to_recycle_bin(path)
                if ok:
                    journal.recycled(path, size, "duplicates")
                    parent.removeChild(child)
                else:
                    failed += 1
                    journal.error(path, err)
        finally:
            journal.close()
        for i in reversed(range(self.dup_tree.topLevelItemCount())):
            if self.dup_tree.topLevelItem(i).childCount() < 2:
                self.dup_tree.takeTopLevelItem(i)
        msg = tr("Перемещено в корзину: {n}", n=len(chosen) - failed)
        if failed:
            msg += "\n" + tr("Не удалось: {n} (подробности в журнале)", n=failed)
        QMessageBox.information(self, tr("Готово"), msg)
        self._refresh_status()

    # -- настройки -----------------------------------------------------------

    def _add_exclusion(self, path: str) -> None:
        current = self.settings.exclusions
        if path and path not in current:
            current.append(path)
            self.settings.exclusions = current
            self.excl_list.addItem(path)

    def _add_exclusion_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(self, tr("Никогда не трогать эту папку"))
        if path:
            self._add_exclusion(str(Path(path)))

    def _remove_exclusion(self) -> None:
        row = self.excl_list.currentRow()
        if row < 0:
            return
        self.excl_list.takeItem(row)
        self.settings.exclusions = [self.excl_list.item(i).text()
                                    for i in range(self.excl_list.count())]

    def _language_changed(self) -> None:
        self.settings.language = self.lang_combo.currentData()
        QMessageBox.information(self, "DiskCleaner",
                                "Язык изменится после перезапуска программы.\n"
                                "The language will change after restarting the program.")

    def _apply_schedule(self) -> None:
        ok, err = set_schedule(self.sched_combo.currentData())
        if not ok:
            QMessageBox.warning(self, tr("Не получилось"),
                                tr("Планировщик заданий вернул ошибку:\n{err}", err=err))
        self._refresh_schedule_status()

    def _refresh_schedule_status(self) -> None:
        self.sched_status.setText(tr("Сейчас: включена") if schedule_exists()
                                  else tr("Сейчас: выключена"))

    # -- мелочи --------------------------------------------------------------

    def _show_extra_paths(self) -> None:
        if self.extra_paths:
            self.extra_label.setText(tr("Свои папки:") + "\n"
                                     + "\n".join(str(p) for p in self.extra_paths))
        else:
            self.extra_label.setText(tr("Свои папки: не выбраны"))

    def _add_extra_path(self) -> None:
        path = QFileDialog.getExistingDirectory(self, tr("Папка для очистки"))
        if not path:
            return
        ok, reason = engine.is_valid_root(Path(path))
        if not ok:
            QMessageBox.warning(self, tr("Папка защищена"),
                                tr("{path}\n\nЭту папку чистить нельзя: {reason}",
                                   path=path, reason=reason))
            return
        self.extra_paths.append(Path(path))
        self.settings.extra_paths = [str(p) for p in self.extra_paths]
        self._show_extra_paths()

    def _clear_extra_paths(self) -> None:
        self.extra_paths.clear()
        self.settings.extra_paths = []
        self._show_extra_paths()

    def _browse_analyze(self) -> None:
        path = QFileDialog.getExistingDirectory(self, tr("Папка для анализа"),
                                                self.analyze_path.currentText())
        if path:
            self.analyze_path.setCurrentText(path)

    def _browse_duplicates(self) -> None:
        path = QFileDialog.getExistingDirectory(self, tr("Папка для поиска дубликатов"),
                                                self.dup_path.text())
        if path:
            self.dup_path.setText(path)

    def _tree_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if not item or item.data(0, ROLE_KIND) != "target":
            return
        path = Path(item.text(0))
        menu = QMenu(self)
        act = QAction(tr("Показать в проводнике"), self)
        act.triggered.connect(lambda: self._reveal(path))
        menu.addAction(act)
        act = QAction(tr("Никогда не удалять это (в исключения)"), self)

        def exclude() -> None:
            self._add_exclusion(str(path))
            item.setCheckState(0, Qt.CheckState.Unchecked)
            self.hint_label.setText(tr("Добавлено в исключения: {path}", path=path))

        act.triggered.connect(exclude)
        menu.addAction(act)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _path_menu(self, tree: QTreeWidget, pos) -> None:
        item = tree.itemAt(pos)
        target = item.data(0, ROLE_TARGETS) if item else None
        if not target or not isinstance(target, str):
            return
        menu = QMenu(self)
        act = QAction(tr("Показать в проводнике"), self)
        act.triggered.connect(lambda: self._reveal(Path(target)))
        menu.addAction(act)
        menu.exec(tree.viewport().mapToGlobal(pos))

    def _reveal(self, path: Path) -> None:
        """Открывает проводник с выделенным объектом."""
        try:
            if path.exists():
                subprocess.Popen(["explorer", "/select,", str(path)])
        except OSError:
            pass

    def _open_in_shell(self, path: Path) -> None:
        if not path.exists():
            QMessageBox.information(self, tr("Журнала пока нет"),
                                    tr("Журнал появится после первой очистки."))
            return
        os.startfile(str(path))  # noqa: S606 — открываем свой же лог

    def _restart_as_admin(self) -> None:
        """Перезапуск с запросом UAC: так доступны системные папки."""
        if getattr(sys, "frozen", False):
            exe, params = sys.executable, ""
        else:
            pythonw = Path(sys.executable).with_name("pythonw.exe")
            exe = str(pythonw if pythonw.exists() else sys.executable)
            params = f'"{Path(__file__).resolve()}"'
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        if rc > 32:                      # > 32 — запуск успешен
            self.close()

    def _about(self) -> None:
        QMessageBox.about(
            self, tr("О программе"),
            tr("<b>Очистка диска C:</b> версия {v}<br><br>"
               "Удаляет временные файлы, кэши браузеров и программ, дампы падений "
               "и другой мусор Windows 10/11.<br><br>"
               "Безопасность: ничего не удаляется без подтверждения, системные папки "
               "и личные файлы защищены чёрным списком, все удаления пишутся в журнал."
               "<br><br>Журнал: {log}", v=engine.__version__, log=self.log_path))

    def _update_found(self, version: str, url: str) -> None:
        self.update_label.setText(
            f'<a href="{url}">{tr("Доступна версия {v}", v=version)}</a>')

    def _refresh_status(self) -> None:
        parts = [tr("{drive} свободно {free}", drive=d.rstrip("\\"), free=engine.human(free))
                 for d, _total, free in engine.drives_info()]
        admin = tr("администратор") if engine.is_admin() else tr("обычный пользователь")
        self.statusBar().showMessage("   |   ".join(parts + [tr("права: {who}", who=admin)]))

    def _worker_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        self.analyze_progress.setVisible(False)
        self.dup_progress.setVisible(False)
        self._set_scan_button(running=False)
        self._set_delete_button(running=False)
        self._set_dup_button(running=False)
        self.btn_scan.setEnabled(True)
        self.btn_analyze.setEnabled(True)
        QMessageBox.critical(self, tr("Ошибка"), message)

    def closeEvent(self, event) -> None:
        """Не даём закрыть окно во время удаления — иначе останется мусор."""
        if self.delete_worker and self.delete_worker.isRunning():
            answer = QMessageBox.question(
                self, tr("Удаление выполняется"), tr("Дождаться завершения удаления?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer == QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.delete_worker.cancel_event.set()
            self.delete_worker.wait(5000)
        for worker in (self.scan_worker, self.dup_worker):
            if worker and worker.isRunning():
                worker.cancel_event.set()
                worker.wait(3000)
        for worker in (self.analyze_worker, self.update_worker):
            if worker and worker.isRunning():
                worker.terminate()
        event.accept()


def _mtime(path: str) -> float:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def apply_dark_theme(app: QApplication) -> None:
    """Тёмная палитра поверх Fusion — одинаково выглядит на 10 и 11."""
    app.setStyle("Fusion")
    p = QPalette()
    bg, base, text, accent = QColor(32, 33, 36), QColor(24, 25, 28), \
        QColor(228, 228, 231), QColor(66, 133, 244)
    p.setColor(QPalette.ColorRole.Window, bg)
    p.setColor(QPalette.ColorRole.WindowText, text)
    p.setColor(QPalette.ColorRole.Base, base)
    p.setColor(QPalette.ColorRole.AlternateBase, bg)
    p.setColor(QPalette.ColorRole.Text, text)
    p.setColor(QPalette.ColorRole.Button, bg)
    p.setColor(QPalette.ColorRole.ButtonText, text)
    p.setColor(QPalette.ColorRole.Highlight, accent)
    p.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    p.setColor(QPalette.ColorRole.ToolTipBase, base)
    p.setColor(QPalette.ColorRole.ToolTipText, text)
    p.setColor(QPalette.ColorRole.Mid, QColor(140, 142, 148))
    p.setColor(QPalette.ColorRole.Link, QColor(138, 180, 248))
    app.setPalette(p)


def main() -> int:
    if "--auto" in sys.argv:
        return run_auto()
    app = QApplication(sys.argv)
    app.setApplicationName("DiskCleaner")
    settings = Settings()
    apply_language(settings)
    apply_dark_theme(app)
    window = MainWindow(settings)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
