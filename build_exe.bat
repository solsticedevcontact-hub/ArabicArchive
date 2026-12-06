@echo off
chcp 65001 >nul
pip install -r requirements.txt pyinstaller
pyinstaller --noconfirm --onefile --windowed --name ArabicArchive --collect-all customtkinter main.py
echo.
echo تم! الملف في: dist\ArabicArchive.exe
pause
