# -*- coding: utf-8 -*-
"""
i18n.py — перевод интерфейса DiskCleaner (русский / английский).

Строки в коде пишутся по-русски и оборачиваются в tr(). Для английского
берётся перевод из словаря EN; если перевода нет — показывается оригинал.
Язык по умолчанию — язык интерфейса Windows (русский для ru/uk/be/kk).

Чтобы добавить язык: скопируйте словарь EN, переведите значения и
добавьте его в LANGUAGES.
"""

from __future__ import annotations

import ctypes

_LANG = "ru"


def detect_language() -> str:
    """Язык интерфейса Windows: ru для русско-, украино-, белорусско- и казахоязычных."""
    try:
        lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
    except (AttributeError, OSError):
        return "ru"
    return "ru" if lang_id in (0x19, 0x22, 0x23, 0x3F) else "en"


def set_language(lang: str | None) -> str:
    """lang: 'ru', 'en' или None (автоопределение). Возвращает выбранный язык."""
    global _LANG
    _LANG = lang if lang in LANGUAGES else detect_language()
    return _LANG


def current_language() -> str:
    return _LANG


def tr(text: str, **kw) -> str:
    """Перевод строки + подстановка {параметров}."""
    table = LANGUAGES.get(_LANG)
    if table is not None:
        text = table.get(text, text)
    return text.format(**kw) if kw else text


EN: dict[str, str] = {
    # --- шаги сканирования
    "Временные файлы Windows…": "Windows temporary files…",
    "Кэш браузеров…": "Browser cache…",
    "Кэш программ…": "App cache…",
    "Кэш Telegram…": "Telegram cache…",
    "Остатки драйверов…": "Driver leftovers…",
    "Дампы падений…": "Crash dumps…",
    "Кэш миниатюр…": "Thumbnail cache…",
    "Кэш шейдеров…": "Shader cache…",
    "Кэши пакетных менеджеров…": "Package manager caches…",
    "Старые .tmp/.log/.dmp/.bak…": "Old .tmp/.log/.dmp/.bak…",
    "Старые установщики в «Загрузках»…": "Old installers in Downloads…",
    "Пользовательские папки…": "Custom folders…",
    "Корзина…": "Recycle Bin…",
    "Ищу крупные системные файлы…": "Looking for large system files…",
    "Очистка корзины…": "Emptying the Recycle Bin…",

    # --- категории
    "Временные файлы Windows": "Windows temporary files",
    "Кэш браузеров": "Browser cache",
    "Кэш программ (Discord, Steam, VS Code…)": "App cache (Discord, Steam, VS Code…)",
    "Кэш Telegram и AyuGram": "Telegram & AyuGram cache",
    "Остатки установщиков драйверов": "Driver installer leftovers",
    "Старые установщики и архивы в «Загрузках»": "Old installers and archives in Downloads",
    "Дампы падений и отчёты об ошибках": "Crash dumps and error reports",
    "Корзина": "Recycle Bin",
    "Windows Update (кэш и логи)": "Windows Update (cache and logs)",
    "Старые .tmp/.log/.dmp/.bak": "Old .tmp/.log/.dmp/.bak",
    "Кэш миниатюр": "Thumbnail cache",
    "Кэш шейдеров (NVIDIA/AMD/DirectX/Steam)": "Shader cache (NVIDIA/AMD/DirectX/Steam)",
    "Кэши пакетных менеджеров": "Package manager caches",
    "Пользовательские папки": "Custom folders",

    # --- подсказки к категориям
    "Содержимое %TEMP%, C:\\Windows\\Temp и временные папки приложений Store":
        "Contents of %TEMP%, C:\\Windows\\Temp and Store app temp folders",
    "Кэш Chrome, Edge, Firefox, Opera, Yandex, Brave, Vivaldi "
    "(пароли, история и вкладки не трогаются)":
        "Chrome, Edge, Firefox, Opera, Yandex, Brave, Vivaldi cache "
        "(passwords, history and tabs are not touched)",
    "Кэш Discord, Steam, VS Code, Spotify, Epic и других программ — "
    "находится автоматически. Логины и настройки не трогаются":
        "Discord, Steam, VS Code, Spotify, Epic and other apps — detected "
        "automatically. Logins and settings are not touched",
    "Фото и видео из чатов Telegram/AyuGram — скачаются заново при "
    "открытии. Переписка и аккаунты не трогаются":
        "Photos and videos from Telegram/AyuGram chats — re-downloaded when "
        "opened. Messages and accounts are not touched",
    "Очищается системным API, восстановить будет нельзя":
        "Emptied via the system API, cannot be restored",
    "Скачанные пакеты обновлений, кэш оптимизации доставки, логи CBS/DISM":
        "Downloaded update packages, Delivery Optimization cache, CBS/DISM logs",
    "C:\\NVIDIA и C:\\AMD — распакованные установщики драйверов":
        "C:\\NVIDIA and C:\\AMD — extracted driver installers",
    "Дампы падений (.dmp, MEMORY.DMP) и отчёты об ошибках Windows":
        "Crash dumps (.dmp, MEMORY.DMP) and Windows error reports",
    ".tmp/.log/.dmp/.bak старше указанного числа дней":
        ".tmp/.log/.dmp/.bak older than the given number of days",
    "thumbcache_*.db — Windows пересоздаст сам": "thumbcache_*.db — Windows rebuilds it",
    "Ускоряет запуск программ; чистить не обязательно":
        "Speeds up app launch; cleaning is optional",
    "Скомпилированные шейдеры NVIDIA/AMD/DirectX и Steam":
        "Compiled NVIDIA/AMD/DirectX and Steam shaders",
    "pip, uv, npm, cargo, gradle, maven — придётся качать заново":
        "pip, uv, npm, cargo, gradle, maven — will be downloaded again",
    "Установщики, архивы и образы в «Загрузках» — ничего не отмечается "
    "автоматически, выбирайте сами":
        "Installers, archives and images in Downloads — nothing is selected "
        "automatically, choose yourself",

    # --- известные кэши (анализ)
    "кэш pip (колёса Python)": "pip cache (Python wheels)",
    "кэш uv": "uv cache",
    "кэш npm": "npm cache",
    "кэш Yarn": "Yarn cache",
    "хранилище pnpm": "pnpm store",
    "кэш Cargo (исходники+архивы crates)": "Cargo cache (crate sources and archives)",
    "удалить registry\\cache и registry\\src": "delete registry\\cache and registry\\src",
    "тулчейны Rust": "Rust toolchains",
    "rustup toolchain uninstall <лишние>": "rustup toolchain uninstall <unused>",
    "кэш Gradle": "Gradle cache",
    "удалить caches вручную": "delete caches manually",
    "репозиторий Maven": "Maven repository",
    "удалить старые версии": "delete old versions",
    "пакеты NuGet": "NuGet packages",
    "кэш NuGet": "NuGet cache",
    "модули Go": "Go modules",
    "временные файлы": "temporary files",
    "этот скрипт, категория temp": "this program, category temp",
    "дампы падений": "crash dumps",
    "этот скрипт, категория oldfiles": "this program, category oldfiles",
    "профиль и кэш Chrome": "Chrome profile and cache",
    "этот скрипт, категория browsers": "this program, category browsers",
    "профиль и кэш Edge": "Edge profile and cache",
    "кэш Firefox": "Firefox cache",
    "образы и данные Docker Desktop": "Docker Desktop images and data",
    "данные UWP-приложений (в т.ч. WSL)": "UWP app data (including WSL)",
    "смотреть подпапки по размеру": "check subfolders by size",
    "установленные программы (VS Code и т.п.)": "installed programs (VS Code etc.)",
    "удалять только через деинсталлятор": "remove only via the uninstaller",
    "кэши и логи VS Code": "VS Code caches and logs",
    "удалить Cache/CachedData/logs": "delete Cache/CachedData/logs",
    "расширения VS Code": "VS Code extensions",
    "удалить неиспользуемые": "remove unused ones",
    "кэш Discord": "Discord cache",
    "удалить Cache/Code Cache/GPUCache": "delete Cache/Code Cache/GPUCache",
    "кэш Slack": "Slack cache",
    "удалить Cache/Service Worker": "delete Cache/Service Worker",
    "кэш Spotify": "Spotify cache",
    "настройки -> хранилище": "Settings -> Storage",
    "кэш Unity": "Unity cache",
    "Unity Hub -> очистка кэша": "Unity Hub -> clear cache",
    "удалить DerivedDataCache": "delete DerivedDataCache",
    "кэши IDE JetBrains": "JetBrains IDE caches",
    "кэш Steam": "Steam cache",
    "Steam -> загрузки -> очистить кэш": "Steam -> Downloads -> Clear cache",
    "кэш Battle.net": "Battle.net cache",
    "можно удалять": "safe to delete",
    "кэш Epic Games": "Epic Games cache",
    "удалить Saved\\webcache": "delete Saved\\webcache",
    "служебный кэш Windows": "Windows service cache",
    "кэш шейдеров DirectX": "DirectX shader cache",
    "пересоздаётся автоматически": "rebuilt automatically",
    "кэш шейдеров NVIDIA": "NVIDIA shader cache",
    "OneDrive (может быть только в облаке)": "OneDrive (may be cloud-only)",
    "«Освободить место» в контекстном меню": "\"Free up space\" in the context menu",
    "загрузки — обычно главный кандидат": "Downloads — usually the main candidate",
    "разобрать вручную": "sort out manually",

    # --- подсказки «вручную»
    "Предыдущая версия Windows": "Previous Windows installation",
    "Временные файлы установки Windows": "Windows setup temporary files",
    "Установочные образы Windows Update": "Windows Update installation images",
    "Параметры → Система → Память → Временные файлы, или cleanmgr /sageset":
        "Settings → System → Storage → Temporary files, or cleanmgr /sageset",
    "Файл гибернации hiberfil.sys": "Hibernation file hiberfil.sys",
    "если не пользуетесь гибернацией: powercfg /h off (от администратора)":
        "if you don't use hibernation: powercfg /h off (as administrator)",
    "Хранилище компонентов WinSxS (старые версии обновлений)":
        "WinSxS component store (old update versions)",
    "DISM /Online /Cleanup-Image /StartComponentCleanup (от администратора)":
        "DISM /Online /Cleanup-Image /StartComponentCleanup (as administrator)",
    "Точки восстановления системы": "System restore points",
    "Свойства системы → Защита системы → Настроить → Удалить":
        "System Properties → System Protection → Configure → Delete",
    "Старые версии драйвера {vendor} в DriverStore ({count} шт.)":
        "Old {vendor} driver versions in DriverStore ({count})",
    "утилита DriverStore Explorer (RAPR) или pnputil /delete-driver oemNN.inf "
    "(от администратора)":
        "DriverStore Explorer (RAPR) or pnputil /delete-driver oemNN.inf (as administrator)",

    # --- движок: сообщения
    "корень диска": "drive root",
    "в чёрном списке": "blacklisted",
    "содержит защищённый путь {path}": "contains protected path {path}",
    "КОРЕНЬ ОТКЛОНЁН: {path} ({reason})": "ROOT REJECTED: {path} ({reason})",
    "ЗАБЛОКИРОВАНО: {path}": "BLOCKED: {path}",
    "ПРОПУСК symlink/junction: {path}": "SKIPPED symlink/junction: {path}",
    "НЕТ ДОСТУПА: {path} ({reason})": "ACCESS DENIED: {path} ({reason})",
    "ПРОПУСК: {name} запущен — закройте его, чтобы почистить кэш":
        "SKIPPED: {name} is running — close it to clean its cache",
    "распакованный установщик драйвера": "extracted driver installer",
    "полный дамп памяти": "full memory dump",
    "файл": "file",
    "Просмотрено файлов: {n}": "Files scanned: {n}",
    "Сравнение содержимого: {i} из {n}": "Comparing contents: {i} of {n}",
    "SHEmptyRecycleBin вернул код 0x{code:08X}": "SHEmptyRecycleBin returned 0x{code:08X}",
    "код ошибки 0x{code:X}": "error code 0x{code:X}",
    "отменено": "cancelled",
    "в корзину не перемещено: {err}": "not moved to Recycle Bin: {err}",
    "занят или нет прав: {err}": "in use or access denied: {err}",
    "папка не удалена: {err}": "folder not deleted: {err}",
    "нет доступа: {err}": "access denied: {err}",
    "остановлено пользователем": "stopped by user",

    # --- CLI
    "Папка не найдена: {path}": "Folder not found: {path}",
    "Анализ {path} … (может занять пару минут)": "Analyzing {path} … (may take a few minutes)",
    "Готово за {sec:.1f} с. Занято: {size}, файлов: {files}":
        "Done in {sec:.1f} s. Used: {size}, files: {files}",
    ", пропущено по правам: {n}": ", skipped (no access): {n}",
    "Плюс {size} в облачных заглушках (OneDrive) — места на диске не занимают.":
        "Plus {size} in cloud placeholders (OneDrive) — they take no disk space.",
    "КРУПНЕЙШИЕ ПАПКИ (глубина {depth})": "LARGEST FOLDERS (depth {depth})",
    "КРУПНЕЙШИЕ ОТДЕЛЬНЫЕ ФАЙЛЫ": "LARGEST FILES",
    "КАТАЛОГИ СБОРКИ — удаляются безопасно, пересоздаются сборкой":
        "BUILD FOLDERS — safe to delete, rebuilt by the build",
    "target → cargo clean; node_modules → npm ci; build/dist → пересобрать":
        "target → cargo clean; node_modules → npm ci; build/dist → rebuild",
    "ИЗВЕСТНЫЕ КЭШИ — что это и чем чистить": "KNOWN CACHES — what they are and how to clean",
    "Ничего крупного из известного списка не найдено.": "Nothing large from the known list found.",
    "{what}; чистить: {how}": "{what}; clean: {how}",
    "ПЛАН ОЧИСТКИ (сухой прогон — ничего не удалено)": "CLEANUP PLAN (dry run — nothing deleted)",
    "ПЛАН ОЧИСТКИ (будет удалено после подтверждения)":
        "CLEANUP PLAN (will be deleted after confirmation)",
    "{title}: {size} (файлов: {files})": "{title}: {size} (files: {files})",
    "{title}: {size} (объектов: {count}, файлов: {files})":
        "{title}: {size} (items: {count}, files: {files})",
    "ещё {n} объект(ов) на {size}": "{n} more item(s), {size}",
    "⚠ это ваши файлы — проверьте список перед удалением":
        "⚠ these are your files — review the list before deleting",
    "ИТОГО МОЖНО ОСВОБОДИТЬ: {size}": "TOTAL TO FREE: {size}",
    "ОТЧЁТ ОБ ОЧИСТКЕ": "CLEANUP REPORT",
    "файлов: {files:<7} ошибок: {errors}": "files: {files:<7} errors: {errors}",
    "ПЕРЕМЕЩЕНО В КОРЗИНУ: {size} — место освободится после её очистки":
        "MOVED TO RECYCLE BIN: {size} — space is freed after emptying it",
    "ОСВОБОЖДЕНО: {size}  ({gb:.2f} ГБ)": "FREED: {size}  ({gb:.2f} GB)",
    "Удалено файлов: {files}, пропущено из-за ошибок доступа: {errors}":
        "Files deleted: {files}, skipped due to access errors: {errors}",
    "Время: {sec:.1f} с": "Time: {sec:.1f} s",
    "Журнал удалений: {path}": "Deletion log: {path}",
    "ДУБЛИКАТЫ: групп {n}, лишнее место {size}": "DUPLICATES: {n} groups, wasted space {size}",
    "{size} × {n} копий": "{size} × {n} copies",
    "… ещё {n} групп": "… {n} more groups",
    "Программа дубликаты не удаляет — решите сами, какую копию оставить.":
        "Duplicates are not deleted — decide yourself which copy to keep.",
    "Очистка диска C: от временных и мусорных файлов (Windows 10/11).":
        "Clean drive C: of temporary and junk files (Windows 10/11).",
    "По умолчанию — сухой прогон. Для реального удаления добавьте --apply.":
        "Dry run by default. Add --apply to actually delete.",
    "только анализ: показать, чем занято место в папке "
    "(по умолчанию — профиль пользователя). Ничего не удаляет.":
        "analysis only: show what takes space in a folder (default: user profile). "
        "Deletes nothing.",
    "найти одинаковые файлы в папке (только показ)": "find identical files in a folder (report only)",
    "минимальный размер файла для поиска дубликатов, МБ (по умолчанию 1)":
        "minimum file size for duplicate search, MB (default 1)",
    "глубина дерева в режиме --analyze (по умолчанию 2)": "tree depth for --analyze (default 2)",
    "реально удалять (иначе только показать план)": "actually delete (otherwise only show the plan)",
    "не спрашивать подтверждение (для планировщика задач)":
        "do not ask for confirmation (for Task Scheduler)",
    "перемещать в корзину вместо удаления (место не освобождается)":
        "move to Recycle Bin instead of deleting (space is not freed)",
    "удалять .tmp/.log/.dmp/.bak старше N дней (по умолчанию 7)":
        "delete .tmp/.log/.dmp/.bak older than N days (default 7)",
    "минимальный возраст объектов в %%TEMP%% в днях (по умолчанию 1)":
        "minimum age of items in %%TEMP%% in days (default 1)",
    "возраст установщиков в «Загрузках» в днях (по умолчанию 30)":
        "age of installers in Downloads in days (default 30)",
    "через запятую: {list} (или all)": "comma-separated: {list} (or all)",
    "исключить категории через запятую": "exclude categories, comma-separated",
    "никогда не трогать эту папку (можно указать несколько раз)":
        "never touch this folder (can be repeated)",
    "дополнительная папка для очистки (можно указать несколько раз)":
        "additional folder to clean (can be repeated)",
    "в папках из --path удалять любые файлы старше --days, а не только мусорные расширения":
        "in --path folders delete any files older than --days, not only junk extensions",
    "переопределить список расширений, например: .tmp,.log,.dmp":
        "override the extension list, e.g.: .tmp,.log,.dmp",
    "путь к журналу удалений (по умолчанию рядом со скриптом)":
        "path to the deletion log (default: next to the script)",
    "сколько крупнейших объектов показывать в каждой категории":
        "how many largest items to show per category",
    "язык вывода (по умолчанию — язык Windows)": "output language (default: Windows language)",
    "без прогресс-бара": "no progress bar",
    "Неизвестные категории: {bad}. Доступно: {ok}": "Unknown categories: {bad}. Available: {ok}",
    "УДАЛИТЬ": "DELETE",
    "Будет удалено примерно {size}.": "About {size} will be deleted.",
    "Объекты будут перемещены в корзину — их можно восстановить.":
        "Items will be moved to the Recycle Bin — they can be restored.",
    "Отменить удаление после подтверждения будет НЕЛЬЗЯ (корзина не используется).":
        "Deletion CANNOT be undone after confirmation (Recycle Bin is not used).",
    "Введите {word} для подтверждения (или Enter для отмены): ":
        "Type {word} to confirm (or press Enter to cancel): ",
    "Поиск дубликатов в {path} …": "Searching for duplicates in {path} …",
    "УДАЛЕНИЕ": "DELETE",
    "СУХОЙ ПРОГОН": "DRY RUN",
    "В КОРЗИНУ": "TO RECYCLE BIN",
    "Очистка диска {drive}  |  режим: {mode}": "Cleaning drive {drive}  |  mode: {mode}",
    "Категории: {list}": "Categories: {list}",
    "Права администратора: {v}": "Administrator rights: {v}",
    "да": "yes",
    "НЕТ (часть системных папок будет пропущена)": "NO (some system folders will be skipped)",
    "ВНИМАНИЕ: запущены {list} — часть кэша будет занята и пропущена.":
        "WARNING: {list} running — some cache will be in use and skipped.",
    "Сканирование…": "Scanning…",
    "Сканирование завершено за {sec:.1f} с. Найдено объектов: {n}":
        "Scan finished in {sec:.1f} s. Items found: {n}",
    "Пропущено по вашим исключениям: {n}": "Skipped by your exclusions: {n}",
    "Пропущено/заблокировано ({n}):": "Skipped/blocked ({n}):",
    "… ещё {n}": "… {n} more",
    "МОЖНО ОСВОБОДИТЬ ВРУЧНУЮ (программа это не удаляет):":
        "CAN BE FREED MANUALLY (this program does not delete it):",
    "Нечего удалять — диск уже чистый.": "Nothing to delete — the drive is already clean.",
    "Это был сухой прогон. План записан в {path}": "This was a dry run. Plan saved to {path}",
    "Для реального удаления запустите ту же команду с ключом --apply":
        "To actually delete, run the same command with --apply",
    "Отменено пользователем. Ничего не удалено.": "Cancelled by user. Nothing deleted.",
    "Свободное место на {drive} изменилось на {delta} (сейчас свободно {free})":
        "Free space on {drive} changed by {delta} (now free: {free})",
    "Прервано пользователем.": "Interrupted by user.",

    # --- GUI
    "Очистка диска C:  —  версия {v}": "Disk Cleaner  —  version {v}",
    "Очистка": "Cleanup",
    "Анализ диска": "Disk analysis",
    "Дубликаты": "Duplicates",
    "Настройки": "Settings",
    "Что искать": "What to look for",
    "Параметры": "Options",
    "Мусорные файлы старше:": "Junk files older than:",
    "Не трогать в %TEMP% свежее:": "Keep %TEMP% items newer than:",
    "Защита от удаления файлов, с которыми прямо сейчас работают программы":
        "Protects files that programs are using right now",
    "Установщики в «Загрузках» старше:": "Installers in Downloads older than:",
    " дн.": " d",
    " МБ": " MB",
    "Удалять в корзину (можно восстановить)": "Delete to Recycle Bin (can be restored)",
    "Объекты перемещаются в корзину. Это медленнее, и место освободится "
    "только после очистки корзины — зато ошибку можно исправить.":
        "Items are moved to the Recycle Bin. It is slower and space is freed only "
        "after emptying the bin — but mistakes can be undone.",
    "Добавить…": "Add…",
    "Сбросить": "Reset",
    "Свои папки:": "Custom folders:",
    "Свои папки: не выбраны": "Custom folders: none",
    "Сохранить план": "Save plan",
    "Открыть журнал": "Open log",
    "Запустить от администратора": "Run as administrator",
    "Без прав администратора не чистятся C:\\Windows\\Temp, "
    "Prefetch, кэш обновлений и системные дампы":
        "Without administrator rights C:\\Windows\\Temp, Prefetch, update cache "
        "and system dumps are not cleaned",
    "О программе": "About",
    "Объект": "Item",
    "Размер": "Size",
    "Комментарий": "Comment",
    "Отмечено: {size}  ({n} объектов)": "Selected: {size}  ({n} items)",
    "Нажмите «Сканировать». Ничего не удаляется, пока вы не подтвердите удаление.":
        "Press \"Scan\". Nothing is deleted until you confirm.",
    "Сканировать": "Scan",
    "Отмена": "Cancel",
    "Остановить": "Stop",
    "Удалить отмеченное": "Delete selected",
    "Папка или диск:": "Folder or drive:",
    "Обзор…": "Browse…",
    "Анализировать": "Analyze",
    "Показывает, чем занято место. Ничего не удаляет.":
        "Shows what takes up space. Deletes nothing.",
    "Что это": "What it is",
    "Папка:": "Folder:",
    "не меньше": "at least",
    "Найти дубликаты": "Find duplicates",
    "Ищет одинаковые по содержимому файлы. Ничего не удаляется без вашего выбора.":
        "Finds files with identical content. Nothing is deleted without your choice.",
    "Файл": "File",
    "Изменён": "Modified",
    "Отметить все копии, кроме самой старой": "Select all copies except the oldest",
    "Снять отметки": "Clear selection",
    "Отмеченное — в корзину": "Move selected to Recycle Bin",
    "Исключения — эти папки и файлы никогда не удаляются":
        "Exclusions — these folders and files are never deleted",
    "Добавить папку…": "Add folder…",
    "Удалить": "Delete",
    "Автоочистка по расписанию": "Scheduled cleanup",
    "Через Планировщик заданий Windows, без окна. Чистятся категории, отмеченные "
    "на вкладке «Очистка», кроме корзины и «Загрузок». Результат — в журнале.":
        "Runs via Windows Task Scheduler, without a window. Cleans the categories "
        "selected on the Cleanup tab, except the Recycle Bin and Downloads. "
        "Results go to the log.",
    "Выключена": "Off",
    "Каждый день": "Every day",
    "Каждое воскресенье": "Every Sunday",
    "1-го числа каждого месяца": "On the 1st of every month",
    "Применить": "Apply",
    "Сейчас: включена": "Currently: on",
    "Сейчас: выключена": "Currently: off",
    "Прочее": "Other",
    "Как в Windows": "Same as Windows",
    "Русский": "Русский",
    "Проверять обновления при запуске": "Check for updates at startup",
    "Адрес репозитория не задан в этой сборке": "Repository address is not set in this build",
    "Останавливаю…": "Stopping…",
    "Останавливаю после текущего объекта…": "Stopping after the current item…",
    "Нечего искать": "Nothing to search",
    "Отметьте хотя бы одну категорию.": "Select at least one category.",
    "Сканирование отменено.": "Scan cancelled.",
    "Найдено объектов: {n}": "Items found: {n}",
    "пропущено по правам или правилам безопасности: {n}":
        "skipped due to permissions or safety rules: {n}",
    "по вашим исключениям: {n}": "by your exclusions: {n}",
    "запущены: {list} — закройте их, чтобы удалилось больше":
        "running: {list} — close them to delete more",
    "(файлов: {n})": "(files: {n})",
    "(объектов: {n}, файлов: {files})": "(items: {n}, files: {files})",
    "очищается системным API, восстановить нельзя": "emptied via the system API, cannot be restored",
    "… ещё {n} объект(ов) — свёрнуто для скорости": "… {n} more item(s) — collapsed for speed",
    "Можно освободить вручную (программа это не удаляет)":
        "Can be freed manually (this program does not delete it)",
    "безопасно удаляется только штатными средствами Windows":
        "can only be removed safely with Windows tools",
    "Ничего не отмечено": "Nothing selected",
    "Отметьте объекты, которые нужно удалить.": "Select the items to delete.",
    "Будет удалено {n} объектов на {size}.": "{n} items ({size}) will be deleted.",
    "Файлы удаляются НЕ в корзину — восстановить их будет нельзя.":
        "Files are NOT moved to the Recycle Bin — they cannot be restored.",
    "Также будет очищена корзина.": "The Recycle Bin will also be emptied.",
    "Среди них ваши файлы из «Загрузок»: {n} шт.": "Including your files from Downloads: {n}.",
    "Подтверждение удаления": "Confirm deletion",
    "Все удалённые пути будут записаны в {name}": "All deleted paths will be logged to {name}",
    "Перемещено в корзину: {size}": "Moved to Recycle Bin: {size}",
    "Освобождено: {size}": "Freed: {size}",
    "Удалено файлов: {n}": "Files deleted: {n}",
    "Удаление остановлено пользователем.": "Deletion stopped by user.",
    "(пропущено: {n})": "(skipped: {n})",
    "Пропущено из-за занятости или прав доступа: {n}.": "Skipped (in use or no access): {n}.",
    "Это нормально: часть файлов держат работающие программы.":
        "This is normal: some files are held by running programs.",
    "Очистка завершена": "Cleanup finished",
    "Полный список удалённого: {path}": "Full list of deleted items: {path}",
    "Пусто": "Empty",
    "Сначала отсканируйте и отметьте объекты.": "Scan and select items first.",
    "Текстовые файлы (*.txt)": "Text files (*.txt)",
    "План сохранён: {path}": "Plan saved: {path}",
    "Папка не найдена": "Folder not found",
    "Нет такой папки:\n{path}": "No such folder:\n{path}",
    "Сканирую {path} … это может занять пару минут": "Scanning {path} … this may take a few minutes",
    "{path} — занято {size}, файлов: {files}, время: {sec:.1f} с":
        "{path} — used {size}, files: {files}, time: {sec:.1f} s",
    "в облаке (место не занимают): {size}": "in the cloud (no disk space used): {size}",
    "Крупнейшие папки": "Largest folders",
    "{p:.1f}% от общего": "{p:.1f}% of total",
    "Каталоги сборки — пересоздаются сборкой": "Build folders — rebuilt by the build",
    "Известные кэши": "Known caches",
    "Крупнейшие файлы": "Largest files",
    "Поиск отменён.": "Search cancelled.",
    "Найдено групп: {n}, лишнее место: {size}": "Groups found: {n}, wasted space: {size}",
    "{n} одинаковых файла: {name}": "{n} identical files: {name}",
    "лишнее место": "wasted space",
    "Отметьте копии, которые нужно убрать.": "Select the copies to remove.",
    "Так нельзя": "Not allowed",
    "В группе «{name}» отмечены все копии — оставьте хотя бы одну.":
        "All copies in group \"{name}\" are selected — keep at least one.",
    "Переместить в корзину": "Move to Recycle Bin",
    "Переместить в корзину отмеченные файлы: {n} шт.?": "Move {n} selected files to the Recycle Bin?",
    "Перемещено в корзину: {n}": "Moved to Recycle Bin: {n}",
    "Не удалось: {n} (подробности в журнале)": "Failed: {n} (see the log)",
    "Готово": "Done",
    "Никогда не трогать эту папку": "Never touch this folder",
    "Не получилось": "Failed",
    "Планировщик заданий вернул ошибку:\n{err}": "Task Scheduler returned an error:\n{err}",
    "Папка для очистки": "Folder to clean",
    "Папка защищена": "Folder is protected",
    "{path}\n\nЭту папку чистить нельзя: {reason}": "{path}\n\nThis folder cannot be cleaned: {reason}",
    "Папка для анализа": "Folder to analyze",
    "Папка для поиска дубликатов": "Folder to search for duplicates",
    "Показать в проводнике": "Show in Explorer",
    "Никогда не удалять это (в исключения)": "Never delete this (add to exclusions)",
    "Добавлено в исключения: {path}": "Added to exclusions: {path}",
    "Журнала пока нет": "No log yet",
    "Журнал появится после первой очистки.": "The log appears after the first cleanup.",
    "<b>Очистка диска C:</b> версия {v}<br><br>"
    "Удаляет временные файлы, кэши браузеров и программ, дампы падений "
    "и другой мусор Windows 10/11.<br><br>"
    "Безопасность: ничего не удаляется без подтверждения, системные папки "
    "и личные файлы защищены чёрным списком, все удаления пишутся в журнал."
    "<br><br>Журнал: {log}":
        "<b>Disk Cleaner</b> version {v}<br><br>"
        "Removes temporary files, browser and app caches, crash dumps and other "
        "Windows 10/11 junk.<br><br>"
        "Safety: nothing is deleted without confirmation, system folders and personal "
        "files are protected by a blacklist, every deletion is logged."
        "<br><br>Log: {log}",
    "Доступна версия {v}": "Version {v} is available",
    "{drive} свободно {free}": "{drive} free {free}",
    "администратор": "administrator",
    "обычный пользователь": "standard user",
    "права: {who}": "rights: {who}",
    "Ошибка": "Error",
    "Удаление выполняется": "Deletion in progress",
    "Дождаться завершения удаления?": "Wait for the deletion to finish?",
}

LANGUAGES: dict[str, dict[str, str] | None] = {"ru": None, "en": EN}

set_language(None)
