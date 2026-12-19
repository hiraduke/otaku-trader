@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PORT=8765"
set "URL=http://127.0.0.1:%PORT%/"

rem 이미 대시보드가 떠 있으면 새로 띄우지 않고 앱 창만 연다
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri '%URL%api/health' -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 goto openapp

rem pythonw.exe 우선 (콘솔 창 없음) -> 없으면 python 으로 폴백
set "PYW="
where pyw >nul 2>nul && set "PYW=pyw -3"
if not defined PYW (
    where pythonw >nul 2>nul && set "PYW=pythonw"
)
if not defined PYW (
    where py >nul 2>nul && set "PYW=py -3"
)
if not defined PYW (
    where python >nul 2>nul && set "PYW=python"
)
if not defined PYW (
    echo [오류] Python 3 가 설치되어 있지 않습니다. https://www.python.org/downloads/
    pause
    exit /b 1
)

start "" %PYW% "web_dashboard.py" --no-console --no-browser

rem 서버가 응답할 때까지 잠시 기다린다 (최대 약 9초)
powershell -NoProfile -Command "for($i=0;$i -lt 30;$i++){ try { Invoke-WebRequest -UseBasicParsing -Uri '%URL%api/health' -TimeoutSec 1 | Out-Null; exit 0 } catch { Start-Sleep -Milliseconds 300 } }; exit 1"
if errorlevel 1 (
    echo [오류] 대시보드 서버가 시작되지 않았습니다. 아래 로그로 원인을 확인하세요:
    type "logs\console_dry.log" 2>nul
    pause
    exit /b 1
)

:openapp
set "EDGE86=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
set "EDGE64=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
set "CHROME64=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
set "CHROME86=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if exist "%EDGE86%" start "" "%EDGE86%" --start-maximized --app=%URL% & exit /b 0
if exist "%EDGE64%" start "" "%EDGE64%" --start-maximized --app=%URL% & exit /b 0
if exist "%CHROME64%" start "" "%CHROME64%" --start-maximized --app=%URL% & exit /b 0
if exist "%CHROME86%" start "" "%CHROME86%" --start-maximized --app=%URL% & exit /b 0
start "" %URL%
exit /b 0
