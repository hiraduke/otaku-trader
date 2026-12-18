@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 한투 모의투자 봇 - DRY-RUN (주문 없음)

rem ---- Python 찾기 (py 런처 우선, 없으면 python) ----
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% --version >nul 2>nul
if errorlevel 1 (
    echo.
    echo [오류] Python 3 가 설치되어 있지 않습니다.
    echo        https://www.python.org/downloads/ 에서 설치하고
    echo        설치 첫 화면의 "Add python.exe to PATH" 를 꼭 체크하세요.
    echo.
    pause
    exit /b 1
)

rem ---- 키 확인 (값은 화면에 출력하지 않습니다) ----
if "%KIS_PAPER_APP_KEY%"=="" goto nokey
if "%KIS_PAPER_APP_SECRET%"=="" goto nokey

echo ================================================================
echo   DRY-RUN  : 실제 주문을 내지 않습니다
echo              매매 신호와 시뮬레이션 결과만 기록합니다
echo   결과 파일: daily_report_dryrun.csv / daily_summary_dryrun.json
echo ================================================================
echo.
%PY% kis_bot.py --dry-run %*

echo.
echo ----------------------------------------------------------------
echo  끝났습니다. 위 파일을 피클 채팅에 올리시면 바로 분석해 드립니다.
echo ----------------------------------------------------------------
pause
exit /b 0

:nokey
echo.
echo [안내] 한투 모의투자 키가 환경변수에 없습니다.
echo        README_PC.md 의 "3-3. 키 설정" 을 따라 한 번만 설정하시면 됩니다.
echo        (설정 후 새 창에서 다시 실행해 주세요. 값은 화면에 표시하지 않습니다.)
echo.
pause
exit /b 1
