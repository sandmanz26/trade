@echo off
REM Menjalankan agen terus-menerus (riset, sinyal, notifikasi Telegram).
REM Agar berjalan otomatis saat Windows menyala: Task Scheduler -> Create Task ->
REM   Trigger: At log on; Action: Start a program -> file ini; centang "Run whether user is logged on or not".
cd /d "%~dp0\..\.."
call .venv\Scripts\activate
:loop
python -m forex_agent run
echo Agen berhenti (kode %errorlevel%). Memulai ulang dalam 60 detik... (Ctrl+C untuk keluar)
timeout /t 60
goto loop
