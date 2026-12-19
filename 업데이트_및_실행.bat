@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title OTAKU TRADER - 업데이트 및 실행

set "REPO=hiraduke/otaku-trader"
set "BRANCH=main"
set "ZIPURL=https://github.com/hiraduke/otaku-trader/archive/refs/heads/main.zip"
set "APP=%~dp0"
set "TMPD=%TEMP%\otaku_update_%RANDOM%"
set "ZIP=%TMPD%\main.zip"
set "SRC=%TMPD%\src"

echo ================================================================
echo   OTAKU TRADER 업데이트 및 실행
echo   - GitHub %REPO% (%BRANCH%) 최신 코드를 내려받아 반영합니다.
echo   - settings.json / watchlist.json / .env / .kis_keys.json / data\
echo     _dashboard\ / logs\ / *.db / *.csv / daily_summary*.json 는 보존합니다.
echo ================================================================
echo.

where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo [오류] Python 3 가 필요합니다. https://www.python.org/downloads/ 에서 설치하세요.
  pause
  exit /b 1
)

mkdir "%TMPD%" >nul 2>nul
echo [1/4] 최신 코드 내려받는 중...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri '%ZIPURL%' -OutFile '%ZIP%' } catch { Write-Host $_.Exception.Message; exit 1 }"
if errorlevel 1 (
  echo [오류] 내려받지 못했습니다. 인터넷 연결을 확인하세요.
  echo        수동: %ZIPURL%
  rmdir /s /q "%TMPD%" >nul 2>nul
  pause
  exit /b 1
)

echo [2/4] 압축 푸는 중...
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

echo [3/4] 코드만 덮어쓰기 (설정·데이터 보존)...
robocopy "%NEWDIR%" "." /E /XF settings.json watchlist.json .env .env.* .kis_keys.json *.db *.db-wal *.db-shm *.csv daily_summary*.json *.log /XD .git data _dashboard logs _selftest _selftest_dashboard _selftest_v2 _selftest_v202 _selftest_v203 _selftest_v204 __pycache__ /NFL /NDL /NJH /NJS /NP >nul
set "RC=%ERRORLEVEL%"
if %RC% GEQ 8 (
  echo [오류] 파일 복사 중 문제가 있었습니다 ^(robocopy 코드 %RC%^).
  rmdir /s /q "%TMPD%" >nul 2>nul
  pause
  exit /b 1
)

echo [4/4] 대시보드를 실행합니다...
rmdir /s /q "%TMPD%" >nul 2>nul

if exist "%APP%open_dashboard.bat" (
  call "%APP%open_dashboard.bat"
) else (
  %PY% "%APP%web_dashboard.py"
)
endlocal
exit /b 0
