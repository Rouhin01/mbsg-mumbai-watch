@echo off
set /p URL=YouTube match URL: 
set /p TOKEN=GitHub token: 
python relay.py --url "%URL%" --token "%TOKEN%"
pause
