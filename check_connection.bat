@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 한투 모의투자 연결 점검

where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
if "%KIS_PAPER_APP_KEY%"=="" goto nokey
if "%KIS_PAPER_APP_SECRET%"=="" goto nokey

echo 토큰 발급 / 현재가 / 일봉 / 잔고를 확인합니다. 주문은 하지 않습니다.
echo.
%PY% kis_bot.py --check
echo.
pause
exit /b 0

:nokey
echo [안내] 키가 환경변수에 없습니다. README_PC.md 3-3장을 보세요.
echo.
pause
exit /b 1
