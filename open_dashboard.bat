@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 한투 모의투자 봇 - 웹 대시보드

rem ================================================================
rem  더블클릭하면 로컬 웹 대시보드를 켜고 기본 브라우저로 엽니다.
rem  - 주소: http://127.0.0.1:8765 (사용 중이면 다음 포트)
rem  - 내 PC 안에서만 열립니다 (외부 접속 불가)
rem  - 이 창을 닫으면 대시보드가 꺼집니다 (봇은 따로 계속 돕니다)
rem ================================================================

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

echo ================================================================
echo   한투 모의투자 봇 · 웹 대시보드
echo   - 브라우저가 자동으로 열립니다. 안 열리면 표시된 주소를 직접 여세요.
echo   - 이 창을 닫으면 대시보드가 꺼집니다.
echo ================================================================
echo.

%PY% web_dashboard.py %*

echo.
echo 대시보드가 종료되었습니다.
pause
exit /b 0
