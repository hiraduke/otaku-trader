@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 한투 모의투자 봇 - LIVE-PAPER (실제 모의주문)

where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% --version >nul 2>nul
if errorlevel 1 (
    echo.
    echo [오류] Python 3 가 설치되어 있지 않습니다. python.org 에서 설치하세요.
    echo.
    pause
    exit /b 1
)
if "%KIS_PAPER_APP_KEY%"=="" goto nokey
if "%KIS_PAPER_APP_SECRET%"=="" goto nokey
if "%KIS_PAPER_ACCOUNT%"=="" goto nokey

echo ================================================================
echo   LIVE-PAPER : 모의투자 계좌로 실제 주문이 나갑니다
echo   - 실전 계좌는 구조적으로 호출할 수 없습니다
echo   - 1회 200만원 / 최대 5종목 / 당일 재매수 금지
echo ================================================================
echo.
set /p CONF=계속하려면 LIVE 를 입력하고 Enter: 
if /i not "%CONF%"=="LIVE" (
    echo.
    echo 취소했습니다. (아무 주문도 나가지 않았습니다)
    pause
    exit /b 1
)
echo.
%PY% kis_bot.py --live-paper %*

echo.
echo ----------------------------------------------------------------
echo  끝났습니다. 결과 파일: trades.db / daily_report.csv / daily_summary.json
echo ----------------------------------------------------------------
pause
exit /b 0

:nokey
echo.
echo [안내] 키 또는 모의계좌번호가 환경변수에 없습니다. README_PC.md 3-3장을 보세요.
echo.
pause
exit /b 1
