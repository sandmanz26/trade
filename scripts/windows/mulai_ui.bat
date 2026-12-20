@echo off
REM Membuka antarmuka web di http://localhost:8501
cd /d "%~dp0\..\.."
call .venv\Scripts\activate
streamlit run app.py
