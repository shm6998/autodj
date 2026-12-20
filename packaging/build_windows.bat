@echo off
REM Build AutoDJ.exe locally on Windows (needs Python 3.10+ from python.org)
cd /d %~dp0\..
py -m pip install -e .[playback] pyinstaller || exit /b 1
py -m PyInstaller packaging\AutoDJ.spec --noconfirm || exit /b 1
echo.
echo Built dist\AutoDJ.exe
