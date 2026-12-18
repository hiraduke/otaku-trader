@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 모의서버로 봇 연습 실행 (실제 한투 서버 아님)

where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")

echo ================================================================
echo  내 PC 안에서만 도는 가짜 한투 모의서버로 봇을 연습합니다.
echo  - 실제 한투 서버에 접속하지 않습니다 (키도 필요 없습니다)
echo  - 실제 주문이 나가지 않습니다
echo ================================================================
echo.
start "mock" /min %PY% mock_server.py --port 18099
timeout /t 2 >nul
set KIS_PAPER_APP_KEY=MOCKKEY
set KIS_PAPER_APP_SECRET=MOCKSECRET
set KIS_PAPER_ACCOUNT=50123456-01
%PY% kis_bot.py --mock-base http://127.0.0.1:18099 --data-dir _practice --force --rate-limit 0 --once
echo.
echo 연습 결과: _practice 폴더
echo (모의서버 창은 직접 닫으시면 됩니다)
pause
