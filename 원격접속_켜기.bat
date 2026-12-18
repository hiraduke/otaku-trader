@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title OTAKU TRADER - 원격 접속(Cloudflare Tunnel) 켜기
set "PORT=8765"

echo ================================================================
echo   OTAKU TRADER 원격 접속 켜기  (Cloudflare Tunnel)
echo ================================================================
echo.
echo  1. 이 PC 에서 대시보드가 먼저 떠 있어야 합니다.  http://127.0.0.1:%PORT%
echo  2. 외부에서는 https://....trycloudflare.com 주소로 접속합니다.
echo  3. 외부 접속은 대시보드 [설정 - 외부 접속 잠금] 비밀번호로만 들어갈 수 있습니다.
echo     (admin = 전체 권한 / viewer = 조회 전용)
echo  4. 이 창을 닫으면 원격 접속이 끊깁니다.
echo.

where cloudflared >nul 2>nul
if errorlevel 1 (
  echo [안내] cloudflared 가 설치되어 있지 않습니다.
  echo        1^) https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe 를 받습니다.
  echo        2^) 이 폴더에 cloudflared.exe 로 저장하거나 PATH 에 넣습니다.
  echo        3^) winget 을 쓴다면:  winget install --id Cloudflare.cloudflared
  echo.
  pause
  exit /b 1
)

echo [1/2] 대시보드가 떠 있는지 확인합니다...
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:%PORT%/api/health' -TimeoutSec 3 | Out-Null } catch { exit 1 }"
if errorlevel 1 (
  echo   대시보드가 꺼져 있어 함께 엽니다...
  if exist "%~dp0open_dashboard.bat" start "" cmd /c "%~dp0open_dashboard.bat"
  timeout /t 4 /nobreak >nul
)

echo [2/2] Cloudflare Tunnel 을 엽니다. 위에 표시되는 https:// 주소를 복사해 접속하세요.
echo       (외부 주소로 들어오면 비밀번호 로그인 화면이 먼저 뜹니다)
cloudflared tunnel --url http://127.0.0.1:%PORT%
endlocal
