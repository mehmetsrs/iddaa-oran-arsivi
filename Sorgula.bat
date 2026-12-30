@echo off
rem Cift tiklayin: arsivi GitHub'dan gunceller ve sorgu panelini tarayicida acar.
chcp 65001 >nul
cd /d "%~dp0"
title Iddaa Oran Arsivi

echo Arsiv guncelleniyor...
git pull -q
if errorlevel 1 echo (Internet yok veya git hatasi - eldeki arsivle devam ediliyor)

python -c "import fastapi, uvicorn" 2>nul
if errorlevel 1 (
  echo Ilk kurulum: panel bilesenleri yukleniyor...
  python -m pip install -q fastapi uvicorn
)

python -m iddaa_arsiv restore-csv >nul
if errorlevel 1 (
  echo Arsiv yuklenemedi. Pencereyi kapatmak icin bir tusa basin.
  pause >nul
  exit /b 1
)

echo.
echo Panel aciliyor: http://127.0.0.1:8000
echo Isiniz bitince bu pencereyi kapatin.
python -m iddaa_arsiv serve --open
if errorlevel 1 (
  echo.
  echo Panel zaten acik olabilir: tarayicida http://127.0.0.1:8000 adresine gidin.
  start "" http://127.0.0.1:8000
  pause
)
