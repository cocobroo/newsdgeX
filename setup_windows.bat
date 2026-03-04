@echo off
echo Creando carpeta del bot...
mkdir C:\bot 2>nul
echo Instalando dependencias...
pip install playwright tweepy python-dotenv aiosqlite colorlog
playwright install chromium
echo.
echo ===================================
echo  Instalacion completa!
echo  Ahora corre: python C:\bot\bot_all.py
echo ===================================
pause
