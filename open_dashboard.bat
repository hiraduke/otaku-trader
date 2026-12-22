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
rem #1772: 임시 인계 사본은 업데이트 전의 옛 배치 내용이라 :openapp 이 Chrome/Edge --app 큰 창을 띄울 수 있다.
rem   업데이트가 끝났으면(10/11/12/13) 폴더에 새로 반영된 open_dashboard.bat 을 --no-update 로 다시 불러
rem   새 열기 경로(web_dashboard.py --open-url → 기본 브라우저 webbrowser.open 일반 창)로 연다.
if "%RC%"=="10" goto :delegate_updated_bat
if "%RC%"=="12" goto :delegate_updated_bat
if "%RC%"=="11" goto :delegate_updated_bat
if "%RC%"=="13" goto :delegate_updated_bat
goto :health_fallback

:delegate_updated_bat
rem OTAKU_HANDOFF 를 지우지 않으면 새 배치가 다시 :do_apply(업데이트 반영)로 들어가므로 반드시 비운다.
set "OTAKU_HANDOFF="
if exist "%APP%open_dashboard.bat" (
    call "%APP%open_dashboard.bat" --no-update
    exit /b 0
)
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
rem 실행 중인 서버가 있으면 그 서버의 실제 build_sha 를 우선 읽는다 — 디스크의 .update_sha(새 코드)를 붙여
rem 주소창만 새 버전처럼 보이는 불일치를 막는다. 서버가 없을 때만 .update_sha 첫 줄을 쓴다.
set "BUILD="
if exist "%UPDATER%" for /f "usebackq delims=" %%L in (`%PY% "%UPDATER%" --running-sha --port %PORT% 2^>nul`) do if not defined BUILD set "BUILD=%%L"
if defined BUILD goto :read_build_hex
if not exist "%SHAFILE%" goto :read_build_done
for /f "usebackq delims=" %%L in ("%SHAFILE%") do if not defined BUILD set "BUILD=%%L"
:read_build_hex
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
rem #2353: --stop-old 가 가상 연습(dry)·연습용 모의서버 잔류를 먼저 정리한다(모의·실전 봇은 보존).
rem        정리 후에도 %PORT% 에 서버가 응답하면(매매 봇 실행 중 보존) 새 서버를 중복 기동하지 않고 그 화면을 연다.
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri '%BASEURL%api/health' -TimeoutSec 1 | Out-Null; exit 0 } catch { exit 1 }"
if not errorlevel 1 goto :set_build_open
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
rem  #1643: 창 크기·방식 통일 — 브라우저 열기는 web_dashboard.py 의 한 곳(open_dashboard_browser)만 쓴다.
rem   · web_dashboard.py 직접 실행과 open_dashboard.bat · 업데이트_및_실행.bat(→ 이 파일) 모두 같은 함수로 열린다.
rem   · 예전에는 이 파일이 Chrome/Edge 를 --app + 작업 영역 전체 크기(--window-size/--window-position)로
rem     직접 띄워, 직접 실행(기본 브라우저 창)보다 훨씬 높고 크게 열렸다. 그 직접 실행 줄은 제거했다.
rem   · 창 크기·방식·옵션을 바꿀 때는 web_dashboard.py 의 open_dashboard_browser 한 곳만 고치면 된다.
rem   · #4199: 그 함수가 Google Chrome 우선(일반 창 --new-window) → 없으면 시스템 기본 브라우저 폴백 + 1줄 안내로 연다.
rem ================================================================
%PY% "web_dashboard.py" --open-url "%URL%"
exit /b 0
