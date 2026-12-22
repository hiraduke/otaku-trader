@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title OTAKU TRADER - 업데이트 및 실행

set "REPO=hiraduke/otaku-trader"
set "BRANCH=main"
set "ZIPURL=https://github.com/hiraduke/otaku-trader/archive/refs/heads/main.zip"
set "APP=%~dp0"
set "APPARG=%APP%"
if "%APP:~-1%"=="\" set "APPARG=%APP:~0,-1%"
for %%I in ("%APPARG%") do set "APPNAME=%%~nxI"
set "TMPD=%TEMP%\otaku_update_%RANDOM%"
set "ZIP=%TMPD%\main.zip"
set "SRC=%TMPD%\src"

echo ================================================================
echo   OTAKU TRADER 업데이트 및 실행
echo   - GitHub %REPO% (%BRANCH%) 최신 코드를 내려받아 반영합니다.
echo   - 폴더 이름 규칙: otaku-trader 고정 — 버전은 화면 상단 #buildTag 빌드 배지로 확인
echo   - 최종 실행은 open_dashboard.bat 하나만 호출 — 같은 브라우저 열기 경로 · 같은 창 크기
echo   - 브라우저는 Google Chrome 우선 · 일반 창 — 미설치 시 기본 브라우저로 열고 1줄 안내
echo   - 장 중 평일 09:00~15:30 에는 확인 후 진행 — 업데이트 중 자동 주문이 잠깐 멈춥니다
echo   - 업데이트 전 _backup\^<시각^>-^<이전SHA^>\ 자동 백업 — 최근 10개 유지
echo   - watchlist.json 은 Git 추적에서 분리 — 없을 때만 defaults\watchlist.example.json 템플릿으로 최초 생성
echo   - 보존: settings.json / watchlist.json / .env / kis_keys*.json / runtime*.json / console*.log / data\
echo     _dashboard\ / logs\ / backups\ / _backup\ / user_data\ / *.db / *.sqlite* / *.csv / *.bak / daily_summary*.json
echo   - API 키·토큰·.env·*secret* 비밀 파일은 백업에도 복제하지 않고 원본 위치에만 보존합니다.
echo ================================================================
echo.
if /i not "%APPNAME%"=="otaku-trader" echo [안내] 설치 폴더 이름이 표준 otaku-trader 가 아닙니다 — 현재: %APPNAME% · 이름을 바꿔도 설정·데이터는 그대로 유지됩니다. 버전은 화면 상단 #buildTag 로 확인하세요.

where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo [오류] Python 3 가 필요합니다. https://www.python.org/downloads/ 에서 설치하세요.
  pause
  exit /b 1
)

rem ── #3824·#4199·#4221: 원클릭 업데이트 사전 확인 — 장 중(평일 09:00~15:30) 보호 · 가동 중(실전/모의) 확인
set "PF_MARKET=0"
set "PF_SERVER=0"
set "PF_BUSY=0"
set "PF_LABEL=-"
set "PF_BOTS="
set "PF_REAL=0"
for /f "usebackq tokens=1,* delims==" %%A in (`%PY% "%APP%dashboard_updater.py" --app-dir "%APPARG%" --preflight --port 8765 2^>nul`) do set "PF_%%A=%%B"
set "BOTSTXT=%PF_BOTS%"
if defined PF_BOTS (
  set "BOTSTXT=!BOTSTXT:real=실전!"
  set "BOTSTXT=!BOTSTXT:live=모의!"
  set "BOTSTXT=!BOTSTXT:dry=가상!"
  set "BOTSTXT=!BOTSTXT:,=, !"
)
if "%PF_SERVER%"=="1" echo [사전 확인] 대시보드 서버 실행 중 · 빌드 %PF_LABEL% · 가동 중인 자동매매: %BOTSTXT%
if "%PF_SERVER%"=="0" if "%PF_BUSY%"=="1" echo [사전 확인] 포트 8765 에 응답 없는 옛 대시보드 서버가 떠 있습니다 — 안전하게 정리합니다.
if "%PF_SERVER%"=="0" if "%PF_BUSY%"=="0" echo [사전 확인] 대시보드 서버 꺼져 있음 · 가동 중인 자동매매: %BOTSTXT%
if "%PF_REAL%"=="1" echo [가동 중] 실전 자동매매가 실행 중입니다 — 업데이트 중 자동 주문이 잠깐 멈출 수 있습니다.

rem #3824·#4221: 장 중(평일 09:00~15:30) 또는 가동 중 자동매매가 있으면 확인 후 진행 — N 이면 업데이트를 취소한다
if "%PF_MARKET%"=="1" (
  echo.
  echo ================================================================
  echo   [장 중 보호] 지금은 장 중입니다. 평일 09:00~15:30 에는 자동 주문이 돌 수 있습니다.
  echo   업데이트를 위해 대시보드 서버를 다시 시작하는 동안 자동 주문이 잠깐 멈춥니다.
  echo ================================================================
  set /p "ANS=장 중(09:00~15:30)입니다. 업데이트 중 자동 주문이 잠깐 멈춥니다. 계속할까요? (Y/N) "
  if /i not "!ANS!"=="Y" (
    echo [안내] 업데이트를 취소했습니다. 장 마감 후에 다시 실행해 주세요.
    pause
    endlocal
    exit /b 0
  )
) else if not "%PF_BOTS%"=="" (
  echo.
  set /p "ANS2=가동 중인 자동매매가 있습니다. 업데이트 중 자동 주문이 잠깐 멈춥니다. 계속할까요? (Y/N) "
  if /i not "!ANS2!"=="Y" (
    echo [안내] 업데이트를 취소했습니다. 가동 중인 자동매매는 그대로 유지됩니다.
    pause
    endlocal
    exit /b 0
  )
)
rem ── v2.0.4 보완: .git 개발 체크아웃은 조용히 건너뛰거나 ZIP 으로 덮어쓰지 않고 git pull --ff-only 로 안전하게 갱신한다
if exist ".git" (
  echo [안내] .git 개발 체크아웃이 감지되었습니다 — ZIP 덮어쓰기 대신 git pull --ff-only 로 안전하게 갱신합니다.
  if exist "%APP%open_dashboard.bat" (
    call "%APP%open_dashboard.bat"
    endlocal
    exit /b 0
  )
)


mkdir "%TMPD%" >nul 2>nul
echo [1/5] 최신 코드 내려받는 중...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri '%ZIPURL%' -OutFile '%ZIP%' } catch { Write-Host $_.Exception.Message; exit 1 }"
if errorlevel 1 (
  echo [오류] 내려받지 못했습니다. 인터넷 연결을 확인하세요.
  echo        수동: %ZIPURL%
  rmdir /s /q "%TMPD%" >nul 2>nul
  pause
  exit /b 1
)

echo [2/5] 압축 푸는 중...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath '%ZIP%' -DestinationPath '%SRC%' -Force"
if errorlevel 1 (
  echo [오류] 압축을 풀지 못했습니다.
  rmdir /s /q "%TMPD%" >nul 2>nul
  pause
  exit /b 1
)
set "NEWDIR="
for /d %%D in ("%SRC%\otaku-trader-*") do set "NEWDIR=%%D"
if not defined NEWDIR (
  echo [오류] 압축 안에 코드 폴더가 없습니다.
  rmdir /s /q "%TMPD%" >nul 2>nul
  pause
  exit /b 1
)

echo [3/5] 업데이트 전 백업 생성...
rem #886/#892: 실제 코드 반영 직전에 반드시 백업 생성 — 실패하면 덮어쓰지 않고 중단한다(안전 우선)
%PY% "%APP%dashboard_updater.py" --app-dir "%APPARG%" --backup-only
if errorlevel 1 (
  echo [오류] 업데이트 전 백업에 실패해 덮어쓰기를 중단했습니다. logs\update.log 를 확인하세요.
  rmdir /s /q "%TMPD%" >nul 2>nul
  pause
  exit /b 1
)

rem #1339·#1340: 코드를 덮어쓰기 전에 실행 중인 옛 대시보드 서버(python)를 안전하게 먼저 정리한다
rem  · 포트 8765 리스너 + 다른 경로/포트에 남은 이 앱의 대시보드 서버만 종료(타 앱의 무관한 python.exe 는 건드리지 않음)
rem  · 모의·실전 매매 봇(kis_bot.py)이 실행 중이면 종료하지 않고 안내만 남긴다(종료코드 13) · 가상 연습·mock_server 는 정리
echo [3.5/5] 실행 중인 옛 대시보드 서버(python) 정리...
rem #2353: --stop-old 가 가상 연습(dry) 봇·연습용 모의서버 잔류는 먼저 정리하고, 모의·실전 매매 봇은 보존한다.
%PY% "%APP%dashboard_updater.py" --app-dir "%APPARG%" --stop-old --port 8765
set "STOPRC=%ERRORLEVEL%"
if "%STOPRC%"=="13" echo [안내] 실행 중인 매매 봇이 있어 옛 대시보드 서버는 유지합니다 — 새 코드 반영 뒤 자동으로 다시 엽니다.
if "%STOPRC%"=="11" echo [안내] 옛 대시보드 서버를 자동으로 정리하지 못했습니다 — 다음 단계에서 다시 정리합니다.

echo [4/5] 코드만 덮어쓰기 (설정·데이터 보존)...
rem v2.0.4 보완: 실행 중인 이 배치 파일 자신은 덮어쓰지 않는다(open_dashboard.bat 은 새 버전으로 갱신)
rem #886/#892: watchlist.json·설정·키·토큰·런타임·DB·sqlite·로그·백업 폴더는 절대 덮어쓰지 않는다
robocopy "%NEWDIR%" "." /E /XF settings.json settings*.json watchlist.json watchlist.json.backup.json .env .env.* *.env kis_keys*.json .kis_keys.json .kis_token_cache.json kis_token_cache.json runtime*.json console*.log daily_summary*.json *.db *.db-wal *.db-shm *.db-journal *.sqlite *.sqlite* *.csv *.log *.bak *.backup.json .update_sha .update_sha.tmp 업데이트_및_실행.bat /XD .git data _dashboard logs backups _backup user_data _selftest _selftest_dashboard _selftest_v2 _selftest_v202 _selftest_v203 _selftest_v204 __pycache__ .venv venv /NFL /NDL /NJH /NJS /NP >nul
set "RC=%ERRORLEVEL%"
if %RC% GEQ 8 (
  echo [오류] 파일 복사 중 문제가 있었습니다 ^(robocopy 코드 %RC%^).
  rmdir /s /q "%TMPD%" >nul 2>nul
  pause
  exit /b 1
)

echo [5/5] 대시보드를 실행합니다...
rmdir /s /q "%TMPD%" >nul 2>nul

rem #902·#1643: 최종 대시보드 실행은 open_dashboard.bat 하나로 통일 — 브라우저 열기 경로·창 크기·방식을 이 파일에 따로 두지 않는다
rem       (open_dashboard.bat 이 공용 열기 함수 하나로 직접 실행과 같은 창 크기·방식으로 연다).
if exist "%APP%open_dashboard.bat" (
  call "%APP%open_dashboard.bat"
  endlocal
  exit /b 0
)
echo [오류] open_dashboard.bat 이 없어 대시보드를 열 수 없습니다. GitHub 최신 ZIP 을 다시 내려받아 주세요.
pause
endlocal
exit /b 1
