@echo off
rem ---------------------------------------------------------------
rem  AudioBuddy 打包脚本：产出 dist\AudioBuddy\AudioBuddy.exe
rem  需要先: pip install -r requirements.txt
rem ---------------------------------------------------------------
chcp 65001 >nul
cd /d "%~dp0"

python tests\make_icon.py
python -m PyInstaller --noconfirm --clean --windowed --onedir ^
  --name AudioBuddy ^
  --icon icon.ico ^
  --hidden-import comtypes.stream ^
  --hidden-import pystray._win32 ^
  --collect-submodules websockets ^
  --exclude-module tkinter.test ^
  run.py

if errorlevel 1 (
  echo.
  echo [失败] 打包出错，请看上方输出
  pause
  exit /b 1
)

copy /y extension\INSTALL.md dist\AudioBuddy\ >nul
xcopy /y /i extension dist\AudioBuddy\extension >nul
echo.
echo [完成] 输出目录: %cd%\dist\AudioBuddy\
echo        主程序   : dist\AudioBuddy\AudioBuddy.exe
pause
