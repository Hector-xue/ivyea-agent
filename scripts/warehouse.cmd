@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
py -3.12 -I -X utf8 warehouse_menu.py
if errorlevel 1 (
  echo.
  echo Please install Python 3.12 x64 with the Windows py launcher and extract the complete package.
  pause
)
popd
endlocal
