@echo off
chcp 65001 >nul
setlocal EnableExtensions
rem ================================================================
rem  OTAKU TRADER · 대시보드 실행 + GitHub 자동 업데이트 (v2.0.4 보완)
rem   - 실행할 때마다 GitHub hiraduke/otaku-trader main 최신 커밋을 확인한다.
rem   - 새 코드가 있으면 설정·DB·키를 보존한 채 코드만 덮어쓴다(open_dashboard.bat 자신 포함).
rem   - 옛 대시보드 서버가 떠 있고 실행 중인 매매 봇이 없으면 서버만 종료했다가 새 코드로 다시 켠다.
rem   - 매매 봇이 실행 중이면 절대 끄지 않고 안내만 남긴다.
rem   - 결과는 콘솔과 logs\update.log 에 항상 남긴다(실패 사유 포함, 조용히 건너뛰지 않음).
rem   - #886: 업데이트 직전 _backup\<시각>-<이전SHA>\ 자동 백업 · 사용자 설정·데이터 절대 보존
rem     (watchlist.json 은 Git 추적에서 분리 — 없을 때만 defaults\watchlist.example.json 으로 최초 생성)
rem   - #886 폴더 이름 규칙: 표준은 otaku-trader 고정(버전 번호 없음) · 버전은 화면 상단 #buildTag 로 확인
rem ================================================================
if not defined OTAKU_APP_DIR set "OTAKU_APP_DIR=%~dp0"
cd /d "%OTAKU_APP_DIR%"
set "APP=%OTAKU_APP_DIR%"
set "APPARG=%APP%"
if "%APP:~-1%"=="\" set "APPARG=%APP:~0,-1%"

rem ── #886 폴더 이름 규칙: 표준은 otaku-trader 고정 — 다르면 친절한 안내만 남기고 실행은 계속한다
for %%I in ("%APPARG%") do set "APPNAME=%%~nxI"
if /i "%APPNAME%"=="otaku-trader" goto :folder_name_ok
echo [안내] 설치 폴더 이름이 표준 otaku-trader 가 아닙니다 — 현재: %APPNAME%
echo        폴더 이름 규칙은 otaku-trader 고정이며 이름을 바꿔도 설정·데이터는 그대로 유지됩니다. 버전은 화면 상단 #buildTag 로 확인하세요.
:folder_name_ok

set "PORT=8765"
set "BASEURL=http://127.0.0.1:%PORT%/"
set "URL=%BASEURL%"
set "LOGDIR=%APP%logs"
set "LOGFILE=%APP%logs\update.log"
set "SHAFILE=%APP%.update_sha"
set "UPDATER=%APP%dashboard_updater.py"

rem ── 콘솔용 Python 찾기 (자동 업데이트 도우미 실행)
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo [오류] Python 3 가 설치되어 있지 않습니다. https://www.python.org/downloads/
        pause
    exit /b 1
)

rem ── 화면용 pythonw 찾기 (콘솔 창 없이 서버 실행)
set "PYW="
where pyw >nul 2>nul && set "PYW=pyw -3"
if not defined PYW (
    where pythonw >nul 2>nul && set "PYW=pythonw"
)
if not defined PYW set "PYW=%PY%"

rem ── 자동 업데이트 건너뛰기: --no-update 인자 또는 OTAKU_NO_UPDATE=1 (긴급 복구용)
set "SKIP_UPD=0"
if /i "%OTAKU_NO_UPDATE%"=="1" set "SKIP_UPD=1"
if /i "%~1"=="--no-update" set "SKIP_UPD=1"
if /i "%~2"=="--no-update" set "SKIP_UPD=1"
if "%SKIP_UPD%"=="1" goto :skip_update

if not exist "%UPDATER%" goto :updater_missing

rem ── 임시 인계 사본(trampoline)에서 실행 중이면 곧바로 실제 반영 단계로 간다
if defined OTAKU_HANDOFF goto :do_apply

rem ── 1단계: 업데이트·서버 재시작 필요 여부 점검 (가볍게 확인만)
%PY% "%UPDATER%" --check --port %PORT%
set "CHK=%ERRORLEVEL%"
if "%CHK%"=="1" goto :handoff
if "%CHK%"=="0" goto :set_build_open
if "%CHK%"=="3" goto :set_build_launch
rem 점검 실패(오프라인 등) 또는 예상 밖 결과 → 헬스체크로 서버 상태만 보고 진행
goto :health_fallback

:handoff
rem ── open_dashboard.bat 자신도 안전하게 새 파일로 덮어쓰기 위해
rem    이 파일을 %TEMP% 로 복사한 사본에 실행을 넘긴다(원본은 곧바로 종료 → 덮어쓰기 안전).
set "TMPBAT=%TEMP%\otaku_open_%RANDOM%%RANDOM%.bat"
copy /y "%~f0" "%TMPBAT%" >nul 2>nul
if errorlevel 1 goto :handoff_fail
set "OTAKU_HANDOFF=1"
start "" /b "%COMSPEC%" /d /c ""%TMPBAT%""
exit /b 0

:handoff_fail
echo [자동 업데이트] 임시 인계 파일을 만들지 못해 현재 파일에서 직접 업데이트를 시도합니다.
set "OPT_KEEP=--keep-bats"
goto :apply_via_temp

:do_apply
rem ── 2단계: 실제 업데이트 반영 + 옛 서버 재시작 판단 (임시 인계 사본에서 실행 중)
set "OPT_KEEP="

:apply_via_temp
rem 업데이터 자신도 새 버전으로 덮어쓸 수 있도록(윈도우 실행 중 파일 잠금 회피) 임시 사본으로 실행한다
set "TMPUPD=%TEMP%\otaku_updater_%RANDOM%%RANDOM%.py"
copy /y "%UPDATER%" "%TMPUPD%" >nul 2>nul
if errorlevel 1 goto :apply_direct
%PY% "%TMPUPD%" --app-dir "%APPARG%" --apply --port %PORT% %OPT_KEEP%
set "RC=%ERRORLEVEL%"
del /q "%TMPUPD%" >nul 2>nul
goto :route_apply

:apply_direct
%PY% "%UPDATER%" --app-dir "%APPARG%" --apply --port %PORT% %OPT_KEEP%
set "RC=%ERRORLEVEL%"
goto :route_apply

:route_apply
if "%RC%"=="10" goto :set_build_launch
if "%RC%"=="12" goto :set_build_launch
if "%RC%"=="11" goto :set_build_open
if "%RC%"=="13" goto :set_build_open
goto :health_fallback

:updater_missing
echo [자동 업데이트] dashboard_updater.py 가 없어 자동 업데이트를 건너뜁니다 — GitHub 에서 최신 ZIP 을 다시 내려받아 주세요.
goto :health_fallback

:skip_update
echo [자동 업데이트] 건너뜀 — --no-update / OTAKU_NO_UPDATE=1
goto :health_fallback

:health_fallback
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri '%BASEURL%api/health' -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 goto :set_build_open
goto :set_build_launch

:set_build_launch
call :read_build
goto :launch

:set_build_open
call :read_build
goto :openapp

:read_build
rem .update_sha 첫 줄(커밋 SHA)을 읽어 --app 주소에 ?v=빌드 꼬리표를 붙인다(브라우저 옛 캐시 방지)
set "BUILD="
if exist "%SHAFILE%" for /f "usebackq delims=" %%L in ("%SHAFILE%") do if not defined BUILD set "BUILD=%%L"
if not defined BUILD goto :read_build_done
for /f "delims=0123456789abcdefABCDEF" %%X in ("%BUILD%") do set "BUILD="
if not defined BUILD goto :read_build_done
set "BUILD=%BUILD:~0,7%"
set "URL=%BASEURL%?v=%BUILD%"
:read_build_done
goto :eof

:launch
rem #1339·#1340: 새 서버를 띄우기 전에 남아 있는 이 앱의 옛 python(web_dashboard.py) 프로세스를 한 번 더 정리한다
rem  · 포트 8765 + 다른 경로/포트의 web_dashboard.py 만 종료(타 앱 python.exe 는 건드리지 않음) · 봇 실행 중이면 보존
if exist "%UPDATER%" %PY% "%UPDATER%" --app-dir "%APPARG%" --stop-old --port %PORT% >nul 2>nul
rem pythonw.exe 우선 (콘솔 창 없음) → 없으면 python 으로 폴백
start "" %PYW% "web_dashboard.py" --no-console --no-browser

rem 서버가 응답할 때까지 잠시 기다린다 (최대 약 12초)
powershell -NoProfile -Command "for($i=0;$i -lt 40;$i++){ try { Invoke-WebRequest -UseBasicParsing -Uri '%BASEURL%api/health' -TimeoutSec 1 | Out-Null; exit 0 } catch { Start-Sleep -Milliseconds 300 } }; exit 1"
if errorlevel 1 (
    echo [오류] 대시보드 서버가 시작되지 않았습니다. 아래 로그로 원인을 확인하세요:
    type "logs\console_dry.log" 2>nul
        pause
    exit /b 1
)

:openapp
rem ================================================================
rem  #898·#902·PR G 창 크기: 작업 표시줄을 뺀 작업 영역(WorkingArea)을 읽어
rem  --window-size=W,H --window-position=L,T 로 작업 영역 전체에 정확히 맞춰 연다.
rem  · PR G: 현재 마우스 커서가 있는 모니터의 작업 영역(Screen.FromPoint(Cursor.Position))을 우선 읽고,
rem    실패하거나 읽지 못하면 주 모니터(PrimaryScreen)로 폴백한다(예외 안전 처리).
rem  · Chromium(Edge/Chrome)은 --start-maximized 와 --window-size 가 함께 오면 --window-size 를
rem    무시하거나, 이전에 기억한 앱 창 상태(캐시된 창 크기·위치)로 뜨는 사례가 있다.
rem    그래서 작업 영역을 읽었을 때는 --start-maximized 없이 --window-size/--window-position 만 넘긴다.
rem  · 작업 영역을 읽지 못했을 때만 --start-maximized 와 --app 옵션으로 폴백한다.
rem  · 업데이트_및_실행.bat 도 최종 실행은 이 파일(open_dashboard.bat) 하나만 호출한다(같은 창 크기·인자).
rem ================================================================
set "WINOPT="
set "WINAREA="
set "AREAFILE=%TEMP%\otaku_workarea_%RANDOM%%RANDOM%.txt"
rem PR G: 마우스 커서가 있는 모니터의 작업 영역을 우선 읽고, 실패하면 주 모니터(PrimaryScreen)로 폴백한다(예외 안전)
powershell -NoProfile -Command "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; $r=$null; try { $r=[System.Windows.Forms.Screen]::FromPoint([System.Windows.Forms.Cursor]::Position).WorkingArea } catch { $r=$null }; if ($null -eq $r) { try { $r=[System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea } catch { $r=$null } }; if ($null -ne $r) { Set-Content -LiteralPath '%AREAFILE%' -Value (($r.Left, $r.Top, $r.Width, $r.Height) -join ' ') -Encoding ascii }" >nul 2>nul
if exist "%AREAFILE%" set /p WINAREA=<"%AREAFILE%"
if exist "%AREAFILE%" del "%AREAFILE%" >nul 2>nul
if defined WINAREA for /f "tokens=1,2,3,4" %%a in ("%WINAREA%") do set "WINOPT=--window-size=%%c,%%d --window-position=%%a,%%b"
set "CHROME64=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
set "CHROME86=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
set "CHROMELOC=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
set "EDGE64=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
set "EDGE86=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
rem #945: 브라우저 우선순위 Chrome(chrome.exe) → Edge(msedge.exe) → 기본 브라우저 (설치 경로·LOCALAPPDATA·PATH 확인)
if defined WINOPT goto :open_fit
rem (폴백) 작업 영역을 읽지 못했을 때만 최대화로 연다
if exist "%CHROME64%" (start "" "%CHROME64%" --start-maximized --app=%URL% & exit /b 0)
if exist "%CHROME86%" (start "" "%CHROME86%" --start-maximized --app=%URL% & exit /b 0)
if exist "%CHROMELOC%" (start "" "%CHROMELOC%" --start-maximized --app=%URL% & exit /b 0)
for /f "delims=" %%i in ('where chrome.exe 2^>nul') do (start "" "%%i" --start-maximized --app=%URL% & exit /b 0)
if exist "%EDGE64%" (start "" "%EDGE64%" --start-maximized --app=%URL% & exit /b 0)
if exist "%EDGE86%" (start "" "%EDGE86%" --start-maximized --app=%URL% & exit /b 0)
for /f "delims=" %%i in ('where msedge.exe 2^>nul') do (start "" "%%i" --start-maximized --app=%URL% & exit /b 0)
goto :open_default

:open_fit
rem 작업 영역 크기·위치로 고정 (--start-maximized 미사용 → 창 상태 캐시·플래그 충돌 회피) · #945 Chrome → Edge → 기본
if exist "%CHROME64%" (start "" "%CHROME64%" --app=%URL% %WINOPT% & exit /b 0)
if exist "%CHROME86%" (start "" "%CHROME86%" --app=%URL% %WINOPT% & exit /b 0)
if exist "%CHROMELOC%" (start "" "%CHROMELOC%" --app=%URL% %WINOPT% & exit /b 0)
for /f "delims=" %%i in ('where chrome.exe 2^>nul') do (start "" "%%i" --app=%URL% %WINOPT% & exit /b 0)
if exist "%EDGE64%" (start "" "%EDGE64%" --app=%URL% %WINOPT% & exit /b 0)
if exist "%EDGE86%" (start "" "%EDGE86%" --app=%URL% %WINOPT% & exit /b 0)
for /f "delims=" %%i in ('where msedge.exe 2^>nul') do (start "" "%%i" --app=%URL% %WINOPT% & exit /b 0)
goto :open_default

:open_default
rem PR G: Chrome·Edge가 모두 없어 기본 브라우저 탭으로 열 때 안내(콘솔 + logs\update.log)
echo [안내] Chrome/Edge가 없어 기본 브라우저 탭으로 열립니다 — 전용 앱 창을 쓰려면 Chrome 또는 Edge 설치를 권장합니다.
if not exist "%LOGDIR%" mkdir "%LOGDIR%" >nul 2>nul
>>"%LOGFILE%" echo [안내] Chrome/Edge가 없어 기본 브라우저 탭으로 열립니다 — 전용 앱 창을 쓰려면 Chrome 또는 Edge 설치를 권장합니다.
start "" %URL%
exit /b 0
