@echo off
rem Build the todo app into a single exe: dist\TodoApp.exe
rem The web app (python app.py) is not affected by this script.
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment...
    python -m venv .venv || goto :error
)

echo [2/3] Installing build tools...
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto :error

echo [3/3] Building exe...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --log-level WARN ^
    --name TodoApp ^
    --add-data "templates;templates" ^
    --add-data "static;static" ^
    desktop.py || goto :error

echo.
echo Done: dist\TodoApp.exe
echo Your todos are saved in todo.db next to the exe.
exit /b 0

:error
echo.
echo Build failed.
exit /b 1
