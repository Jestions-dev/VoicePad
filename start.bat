@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul || (echo 未找到 Python，请先安装 Python 3 并勾选 Add to PATH & pause & exit /b)
python -c "import flask" >nul 2>nul || (echo 首次运行，正在安装 Flask... & python -m pip install flask -q)
start "" http://127.0.0.1:8767
python app.py
pause
