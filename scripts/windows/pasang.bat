@echo off
REM Pemasangan sekali: membuat virtualenv dan memasang dependensi (termasuk MetaTrader5).
cd /d "%~dp0\..\.."
python -m venv .venv || (echo Python 3.10+ belum terpasang. Unduh di https://www.python.org/downloads/ & pause & exit /b 1)
call .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt MetaTrader5
if not exist config.yaml copy config.example.yaml config.yaml
if not exist .env copy .env.example .env
echo.
echo Selesai. Jalankan mulai_ui.bat untuk membuka antarmuka.
pause
