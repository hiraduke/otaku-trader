@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PORT=8765"
set "URL=http://127.0.0.1:%PORT%/"
set "APP=%~dp0"
set "LOGDIR=%APP%logs"
set "LOGFILE=%APP%logs\update.log"
set "SHAFILE=%APP%.update_sha"
set "SHAURL=https://api.github.com/repos/hiraduke/otaku-trader/commits/main"
set "ZIPURL=https://github.com/hiraduke/otaku-trader/archive/refs/heads/main.zip"

rem 이미 대시보드가 떠 있으면 자동 업데이트를 건너뛰고 앱 창만 연다
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri '%URL%api/health' -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 goto openapp

rem 자동 업데이트 건너뛰기: --no-update 인자 또는 OTAKU_NO_UPDATE=1 환경변수 (문제 해결·테스트용)
if /i "%OTAKU_NO_UPDATE%"=="1" goto launch
if /i "%~1"=="--no-update" goto launch
if /i "%~2"=="--no-update" goto launch

:upd_check_git
rem .git 개발 체크아웃은 ZIP 덮어쓰기로 훼손하지 않는다
if exist ".git" goto upd_skip_git

call :upd_log "[자동 업데이트] 시작 — GitHub hiraduke/otaku-trader main 최신 커밋 확인 중"
set "TMPD=%TEMP%\otaku_autoupdate_%RANDOM%%RANDOM%"
mkdir "%TMPD%" >nul 2>nul
if not exist "%TMPD%" goto upd_tmp_fail
set "TMP_SHA=%TMPD%\sha.txt"
set "ZIP=%TMPD%\main.zip"
set "SRC=%TMPD%\src"

rem GitHub API — 최신 커밋 SHA (Accept: application/vnd.github.sha · User-Agent: OTAKU-TRADER-Updater · TLS 1.2 · 4초 타임아웃)
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri '%SHAURL%' -Headers @{ 'Accept' = 'application/vnd.github.sha' } -UserAgent 'OTAKU-TRADER-Updater' -TimeoutSec 4 -OutFile '%TMP_SHA%'; $s = ([IO.File]::ReadAllText('%TMP_SHA%')).Trim(); if ($s -notmatch '^[0-9a-fA-F]{40}$') { exit 2 }; [IO.File]::WriteAllText('%TMP_SHA%', $s) } catch { exit 1 }"
if errorlevel 1 goto upd_sha_fail

set "REMOTE_SHA="
for /f "usebackq delims=" %%S in ("%TMP_SHA%") do if not defined REMOTE_SHA set "REMOTE_SHA=%%S"
if not defined REMOTE_SHA goto upd_sha_fail

set "LOCAL_SHA="
if exist "%SHAFILE%" for /f "usebackq delims=" %%L in ("%SHAFILE%") do if not defined LOCAL_SHA set "LOCAL_SHA=%%L"
if /i "%REMOTE_SHA%"=="%LOCAL_SHA%" goto upd_latest

call :upd_log "[자동 업데이트] 새 커밋 발견 (%REMOTE_SHA%) — 내려받는 중"
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $ProgressPreference = 'SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri '%ZIPURL%' -OutFile '%ZIP%' -TimeoutSec 20 } catch { exit 1 }"
if errorlevel 1 goto upd_dl_fail

powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Expand-Archive -LiteralPath '%ZIP%' -DestinationPath '%SRC%' -Force } catch { exit 1 }"
if errorlevel 1 goto upd_zip_fail

set "NEWDIR="
for /d %%D in ("%SRC%\otaku-trader-*") do set "NEWDIR=%%D"
if not defined NEWDIR goto upd_nodir_fail

rem 코드만 덮어쓰기 — 설정·DB·로그·키·개발/테스트 폴더 보존. .update_sha 와 실행 중인 open_dashboard.bat 도 제외
robocopy "%NEWDIR%" "." /E /XF settings.json watchlist.json .env .env.* .kis_keys.json *.db *.db-wal *.db-shm *.csv daily_summary*.json *.log .update_sha open_dashboard.bat /XD .git data _dashboard logs _selftest _selftest_dashboard _selftest_v2 _selftest_v202 _selftest_v203 _selftest_v204 __pycache__ /NFL /NDL /NJH /NJS /NP >nul
set "RC=%ERRORLEVEL%"
if %RC% GEQ 8 goto upd_copy_fail

echo %REMOTE_SHA%>"%SHAFILE%"
call :upd_log "[자동 업데이트] 완료 — %REMOTE_SHA% 반영 (robocopy 코드 %RC%)"
goto upd_cleanup

:upd_latest
call :upd_log "[자동 업데이트] 최신 상태 — 다운로드 생략 (%REMOTE_SHA%)"
goto upd_cleanup

:upd_skip_git
call :upd_log "[자동 업데이트] .git 개발 체크아웃 감지 — 자동 업데이트 건너뛰고 실행"
goto launch

:upd_tmp_fail
call :upd_log "[자동 업데이트] 임시 폴더를 만들지 못했습니다 — 기존 코드로 실행"
goto launch

:upd_sha_fail
call :upd_log "[자동 업데이트] GitHub 최신 커밋 확인 실패 (오프라인/타임아웃/제한) — 기존 코드로 실행"
goto upd_cleanup

:upd_dl_fail
call :upd_log "[자동 업데이트] 새 코드 다운로드 실패 (오프라인/타임아웃) — 기존 코드로 실행"
goto upd_cleanup

:upd_zip_fail
call :upd_log "[자동 업데이트] 압축 해제 실패 — 기존 코드로 실행"
goto upd_cleanup

:upd_nodir_fail
call :upd_log "[자동 업데이트] 압축 안에 otaku-trader 코드 폴더가 없습니다 — 기존 코드로 실행"
goto upd_cleanup

:upd_copy_fail
call :upd_log "[자동 업데이트] 코드 복사 실패 (robocopy 코드 %RC%) — 기존 코드로 실행"
goto upd_cleanup

:upd_cleanup
if defined TMPD if exist "%TMPD%" rmdir /s /q "%TMPD%" >nul 2>nul
goto launch

:launch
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
rem v2.0.4 보완(1번): 화면 작업 영역(작업 표시줄 제외)을 읽어 전용 앱 창이 작게/화면 밖에 뜨지 않게 크기·위치 폴백을 함께 넘긴다
rem 일부 Windows/Edge·Chrome 에서 --app 창이 --start-maximized 를 무시하는 경우에도 --window-size·--window-position 으로 화면에 맞춰 연다
set "WINOPT="
set "WINAREA="
set "AREAFILE=%TEMP%\otaku_workarea_%RANDOM%%RANDOM%.txt"
powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; $r=[System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea; Set-Content -LiteralPath '%AREAFILE%' -Value (($r.Left, $r.Top, $r.Width, $r.Height) -join ' ') -Encoding ascii" >nul 2>nul
if exist "%AREAFILE%" set /p WINAREA=<"%AREAFILE%"
if exist "%AREAFILE%" del "%AREAFILE%" >nul 2>nul
if defined WINAREA for /f "tokens=1,2,3,4" %%a in ("%WINAREA%") do set "WINOPT=--window-size=%%c,%%d --window-position=%%a,%%b"
set "EDGE86=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
set "EDGE64=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
set "CHROME64=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
set "CHROME86=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if exist "%EDGE86%" start "" "%EDGE86%" --start-maximized --app=%URL% %WINOPT% & exit /b 0
if exist "%EDGE64%" start "" "%EDGE64%" --start-maximized --app=%URL% %WINOPT% & exit /b 0
if exist "%CHROME64%" start "" "%CHROME64%" --start-maximized --app=%URL% %WINOPT% & exit /b 0
if exist "%CHROME86%" start "" "%CHROME86%" --start-maximized --app=%URL% %WINOPT% & exit /b 0
start "" %URL%
exit /b 0

:upd_log
rem 사용법: call :upd_log "메시지" — logs\update.log 에 [시각] 메시지 한 줄 추가
if not exist "%LOGDIR%" mkdir "%LOGDIR%" >nul 2>nul
set "TS="
for /f "delims=" %%T in ('powershell -NoProfile -Command "Get-Date -Format 'yyyy-MM-dd HH:mm:ss'"') do set "TS=%%T"
if not defined TS set "TS=%DATE% %TIME%"
>>"%LOGFILE%" echo [%TS%] %~1
goto :eof
