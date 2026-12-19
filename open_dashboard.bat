@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem ================================================================
rem  OTAKU TRADER · 대시보드 실행 (v2.0.4)
rem   - 까만 콘솔 창을 남기지 않습니다: 이 bat 은 스스로 숨김 모드로 다시 떠서
rem     pythonw.exe(무창)로 web_dashboard.py --no-console 을 띄웁니다.
rem   - 브라우저 탭이 아니라 전용 앱 창 모드(--app)로 엽니다.
rem   - 종료는 화면 오른쪽 아래 [서버 종료] 버튼으로 안전하게 합니다.
rem ================================================================
if not "%~1"=="--hidden" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -WindowStyle Hidden -FilePath '%~f0' -ArgumentList '--hidden'"
    exit /b 0
)

set "PORT=8765"
set "URL=http://127.0.0.1:%PORT%/"

rem 이미 대시보드가 떠 있으면 새로 띄우지 않고 앱 창만 연다
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri '%URL%api/health' -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 goto openapp

rem pythonw.exe 우선 (콘솔 창 없음) → 없으면 python 으로 폴백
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
    exit /b 1
)

start "" %PYW% "%~dp0web_dashboard.py" --no-console --no-browser

rem 서버가 응답할 때까지 잠시 기다린다 (최대 약 9초)
powershell -NoProfile -Command "for($i=0;$i -lt 30;$i++){ try { Invoke-WebRequest -UseBasicParsing -Uri '%URL%api/health' -TimeoutSec 1 | Out-Null; exit 0 } catch { Start-Sleep -Milliseconds 300 } }; exit 1"

:openapp
rem 전용 앱 창 모드 — Edge / Chrome 이 있으면 --app 창으로 연다
set "EDGE86=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
set "EDGE64=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
set "CHROME64=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
set "CHROME86=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if exist "%EDGE86%" start "" "%EDGE86%" --app=%URL% & exit /b 0
if exist "%EDGE64%" start "" "%EDGE64%" --app=%URL% & exit /b 0
if exist "%CHROME64%" start "" "%CHROME64%" --app=%URL% & exit /b 0
if exist "%CHROME86%" start "" "%CHROME86%" --app=%URL% & exit /b 0
start "" %URL%
exit /b 0
