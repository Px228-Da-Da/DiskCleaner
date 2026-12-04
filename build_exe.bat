@echo off
rem Сборка DiskCleaner.exe. Нужен Python 3.8+; PyQt6 и PyInstaller поставятся сами.
rem Параметры передаются в build.py:  build_exe.bat --onedir   или   build_exe.bat --nuitka
chcp 65001 >nul
cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
    echo Python не найден. Установите его с https://www.python.org/ и отметьте "Add to PATH".
    pause
    exit /b 1
)

python -c "import PyQt6, PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo Устанавливаю зависимости из requirements.txt...
    python -m pip install -r requirements.txt
    if errorlevel 1 goto fail
)

echo Проверяю защитные тесты...
python -m unittest discover -s tests
if errorlevel 1 goto fail

python build.py %*
if errorlevel 1 goto fail
pause
exit /b 0

:fail
echo.
echo СБОРКА НЕ УДАЛАСЬ
pause
exit /b 1
