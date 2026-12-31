@echo off
cd /d "%~dp0"
python -c "import cv2, PIL" 2>nul || pip install -r requirements.txt
python human_finder.py
pause