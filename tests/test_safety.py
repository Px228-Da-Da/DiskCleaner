# -*- coding: utf-8 -*-
"""
Тесты защитных механизмов DiskCleaner. Только стандартная библиотека.

Запуск:  python -m unittest discover -s tests -v

Все операции идут во временной папке внутри %TEMP%; системные пути
только проверяются функциями движка, но никогда не удаляются.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cleanup_c as engine  # noqa: E402
import i18n  # noqa: E402


def make_file(path: Path, content: bytes = b"x" * 100, age_days: float = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if age_days:
        t = time.time() - age_days * 86400
        os.utime(path, (t, t))
    return path


def make_junction(link: Path, target: Path) -> bool:
    """Junction не требует прав администратора."""
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                       capture_output=True, text=True)
    return r.returncode == 0


class TempDirTest(unittest.TestCase):
    def setUp(self) -> None:
        i18n.set_language("ru")
        self.tmp = Path(tempfile.mkdtemp(prefix="diskcleaner_test_"))

    def tearDown(self) -> None:
        # junction'ы удаляем первыми, чтобы rmtree не ушёл по ним наружу
        for dirpath, dirnames, _ in os.walk(self.tmp):
            for d in dirnames:
                p = Path(dirpath) / d
                if engine.is_reparse_point(p):
                    os.rmdir(p)
        shutil.rmtree(self.tmp, ignore_errors=True)


class BlacklistTests(unittest.TestCase):
    """Корни очистки: системные и личные папки запрещены всегда."""

    def test_drive_root_rejected(self):
        ok, _ = engine.is_valid_root(engine.SYSTEM_DRIVE)
        self.assertFalse(ok)

    def test_protected_folders_rejected(self):
        protected = [engine.WINDIR, engine.WINDIR / "System32", engine.USERPROFILE,
                     engine.APPDATA, engine.LOCALAPPDATA,
                     engine.SYSTEM_DRIVE / "Program Files",
                     engine.USERPROFILE / "Documents", engine.USERPROFILE / "Desktop",
                     engine.USERPROFILE / "Downloads"]
        for path in protected:
            with self.subTest(path=path):
                ok, _ = engine.is_valid_root(path)
                self.assertFalse(ok, f"{path} must be protected")

    def test_parent_of_protected_rejected(self):
        # C:\Users содержит профиль -> чистить внутри нельзя
        ok, _ = engine.is_valid_root(engine.USERPROFILE.parent)
        self.assertFalse(ok)

    def test_case_and_slashes_do_not_bypass(self):
        sneaky = Path(str(engine.WINDIR).upper().replace("\\", "/") + "/")
        ok, _ = engine.is_valid_root(sneaky)
        self.assertFalse(ok)

    def test_dotdot_does_not_bypass(self):
        sneaky = engine.WINDIR / "Temp" / ".." / "System32"
        ok, _ = engine.is_valid_root(sneaky)
        self.assertFalse(ok)

    def test_temp_subfolder_allowed(self):
        ok, reason = engine.is_valid_root(Path(tempfile.gettempdir()) / "x")
        self.assertTrue(ok, reason)

    def test_is_inside_prefix_trick(self):
        self.assertTrue(engine.is_inside(Path(r"C:\foo\bar"), Path(r"C:\foo")))
        self.assertFalse(engine.is_inside(Path(r"C:\foobar"), Path(r"C:\foo")))
        self.assertFalse(engine.is_inside(Path(r"C:\foo"), Path(r"C:\foo")))


class CollectorTests(TempDirTest):

    def test_only_inside_root(self):
        root = self.tmp / "root"
        inside = make_file(root / "a.tmp")
        outside = make_file(self.tmp / "outside.tmp")
        c = engine.Collector()
        self.assertTrue(c.add_root(root))
        c.add(inside, "temp")
        c.add(outside, "temp")
        c.add(root, "temp")                     # сам корень удалять нельзя
        paths = [t.path for t in c.targets]
        self.assertEqual(paths, [inside])
        self.assertTrue(any("outside.tmp" in s for s in c.skipped))

    def test_junction_not_followed(self):
        root = self.tmp / "root"
        secret = make_file(self.tmp / "secret" / "keep.txt")
        root.mkdir()
        link = root / "link"
        if not make_junction(link, secret.parent):
            self.skipTest("mklink /J недоступен")
        c = engine.Collector()
        c.add_root(root)
        c.add(link, "temp")
        self.assertEqual(c.targets, [])
        self.assertTrue(any("junction" in s for s in c.skipped))

    def test_junction_inside_deleted_tree_survives(self):
        root = self.tmp / "root"
        victim = root / "cache"
        make_file(victim / "junk.bin")
        secret = make_file(self.tmp / "secret" / "keep.txt")
        if not make_junction(victim / "link", secret.parent):
            self.skipTest("mklink /J недоступен")
        c = engine.Collector()
        c.add_root(root)
        c.add(victim, "temp")
        journal = engine.Journal(self.tmp / "log.txt", dry_run=False)
        engine.delete_target(c.targets[0], journal)
        journal.close()
        self.assertFalse(victim.exists())
        self.assertTrue(secret.exists(), "файл за junction'ом не должен пострадать")

    def test_exclusions(self):
        root = self.tmp / "root"
        keep = make_file(root / "keep" / "a.tmp")
        junk = make_file(root / "junk.tmp")
        c = engine.Collector(exclusions=[str(root / "keep")])
        c.add_root(root)
        c.add(keep, "temp")
        c.add(keep.parent, "temp")
        c.add(junk, "temp")
        self.assertEqual([t.path for t in c.targets], [junk])
        self.assertEqual(c.excluded, 2)

    def test_excluded_root_rejected(self):
        root = self.tmp / "root"
        root.mkdir()
        c = engine.Collector(exclusions=[str(self.tmp)])
        self.assertFalse(c.add_root(root))

    def test_file_root_allows_only_direct_files(self):
        folder = self.tmp / "downloads"
        f = make_file(folder / "setup.exe")
        sub = make_file(folder / "sub" / "inner.exe")
        c = engine.Collector()
        self.assertTrue(c.add_file_root(folder))
        c.add(f, "downloads")
        c.add(sub.parent, "downloads")
        c.add(sub, "downloads")
        self.assertEqual([t.path for t in c.targets], [f])

    def test_file_root_refuses_windows_and_drive_root(self):
        c = engine.Collector()
        self.assertFalse(c.add_file_root(engine.SYSTEM_DRIVE))
        self.assertFalse(c.add_file_root(engine.WINDIR))
        self.assertFalse(c.add_file_root(engine.WINDIR / "System32"))

    def test_known_file_whitelist_only(self):
        c = engine.Collector()
        c.add_known_file(engine.WINDIR / "notepad.exe", "crashdumps")
        self.assertEqual(c.targets, [])

    def test_cancel(self):
        root = self.tmp / "root"
        f = make_file(root / "a.tmp")
        event = threading.Event()
        event.set()
        c = engine.Collector(cancel_event=event)
        c.add_root(root)
        with self.assertRaises(engine.ScanCancelled):
            c.add(f, "temp")

    def test_temp_age_filter(self):
        root = self.tmp / "root"
        old = make_file(root / "old.tmp", age_days=10)
        make_file(root / "fresh.tmp")
        c = engine.Collector()
        c.add_root(root)
        for entry in os.scandir(root):
            engine._add_if_old(c, Path(entry.path), "temp", 1)
        self.assertEqual([t.path for t in c.targets], [old])


class DeleteTests(TempDirTest):

    def test_delete_tree_and_readonly(self):
        root = self.tmp / "root"
        victim = root / "cache"
        ro = make_file(victim / "ro.bin")
        make_file(victim / "deep" / "x.bin", b"y" * 50)
        os.chmod(ro, stat.S_IREAD)
        c = engine.Collector()
        c.add_root(root)
        c.add(victim, "temp")
        journal = engine.Journal(self.tmp / "log.txt", dry_run=False)
        freed, files, errors = engine.delete_target(c.targets[0], journal)
        journal.close()
        self.assertEqual((freed, files, errors), (150, 2, 0))
        self.assertFalse(victim.exists())
        self.assertTrue(root.exists(), "корень должен остаться")
        log = (self.tmp / "log.txt").read_text(encoding="utf-8")
        self.assertIn("DEL\ttemp\t100", log)

    def test_clean_stops_on_cancel(self):
        root = self.tmp / "root"
        files = [make_file(root / f"{i}.tmp") for i in range(3)]
        c = engine.Collector()
        c.add_root(root)
        for f in files:
            c.add(f, "temp")
        event = threading.Event()
        event.set()
        journal = engine.Journal(self.tmp / "log.txt", dry_run=False)
        stats = engine.clean(c.targets, journal, cancel_event=event)
        journal.close()
        self.assertEqual(stats, {})
        self.assertTrue(all(f.exists() for f in files))

    def test_journal_rotation(self):
        log = self.tmp / "log.txt"
        log.write_bytes(b"x" * (engine.Journal.MAX_SIZE + 1))
        engine.Journal(log, dry_run=True).close()
        self.assertTrue((self.tmp / "log.old.txt").exists())
        self.assertLess(log.stat().st_size, 1000)


class ScanHelpersTests(TempDirTest):

    def test_tree_info(self):
        make_file(self.tmp / "a" / "1.bin", b"1" * 10, age_days=5)
        newest = make_file(self.tmp / "a" / "b" / "2.bin", b"2" * 20)
        size, files, mtime = engine.tree_info(self.tmp / "a")
        self.assertEqual((size, files), (30, 2))
        self.assertAlmostEqual(mtime, newest.stat().st_mtime, delta=2)

    def test_duplicates(self):
        data = os.urandom(300 * 1024)
        a = make_file(self.tmp / "a.bin", data)
        b = make_file(self.tmp / "sub" / "b.bin", data)
        make_file(self.tmp / "c.bin", data[:-1] + b"\0")   # тот же размер, другое содержимое
        groups = engine.find_duplicates(self.tmp, min_size=1)
        self.assertEqual(len(groups), 1)
        self.assertEqual(sorted(groups[0][1]), sorted([str(a), str(b)]))


class I18nTests(unittest.TestCase):

    def tearDown(self) -> None:
        i18n.set_language("ru")

    def test_ru_passthrough(self):
        i18n.set_language("ru")
        self.assertEqual(i18n.tr("Найдено объектов: {n}", n=3), "Найдено объектов: 3")

    def test_en(self):
        i18n.set_language("en")
        self.assertEqual(i18n.tr("Найдено объектов: {n}", n=3), "Items found: 3")
        self.assertEqual(engine.cat_title("recyclebin"), "Recycle Bin")

    def test_every_category_translated(self):
        for title in engine.CATEGORY_TITLES.values():
            if any("а" <= ch.lower() <= "я" for ch in title):   # «Prefetch» переводить не нужно
                self.assertIn(title, i18n.EN)


@unittest.skipUnless(__import__("importlib").util.find_spec("PyQt6"), "PyQt6 не установлен")
class GuiHelpersTests(unittest.TestCase):

    def test_version_compare(self):
        import cleanup_gui
        self.assertGreater(cleanup_gui.version_tuple("1.10.0"), cleanup_gui.version_tuple("1.9.9"))
        self.assertEqual(cleanup_gui.version_tuple("v1.2"), (1, 2))

    def test_schedule_never_touches_downloads_or_bin(self):
        self.assertTrue({"downloads", "recyclebin"} <= engine.NEVER_AUTO)

    def test_schedule_command(self):
        import cleanup_gui
        args = cleanup_gui.schedule_command("weekly")
        self.assertIn("/Create", args)
        self.assertIn("--auto", args[args.index("/TR") + 1])
        self.assertEqual(cleanup_gui.schedule_command("off")[0], "/Delete")


if __name__ == "__main__":
    unittest.main()
