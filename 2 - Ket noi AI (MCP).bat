@echo off
chcp 65001 >nul
pushd "%~dp0"
set PYTHONUTF8=1
rem Chi khoi dong: moi cau hoi do kb.py hoi, nen ten thu muc hay duong dan go vao co ky tu gi cung khong lam vo file nay.
if not exist ".venv\Scripts\python.exe" echo Chua cai dat. Hay bam dup "1 - Mo trang chinh.bat" mot lan truoc, lan dau no tu cai dat. & pause & exit /b 1
".venv\Scripts\python.exe" scripts\kb.py mcp-config --menu
pause
