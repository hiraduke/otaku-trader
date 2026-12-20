@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem ================================================================
rem  OTAKU TRADER · 바로가기 설치 (v2.0.4)
rem   - 바탕화면과 Windows 시작메뉴에 "OTAKU TRADER.lnk" 바로가기를 만듭니다.
rem   - 바로가기는 이 폴더의 open_dashboard.bat 을 실행합니다.
rem   - open_dashboard.bat 이 콘솔 창 없이 대시보드를 켜고 기본 브라우저 창으로 엽니다.
rem ================================================================
set "APP_DIR=%~dp0"
set "TARGET=%~dp0open_dashboard.bat"
if not exist "%TARGET%" (
    echo [오류] open_dashboard.bat 을 찾지 못했습니다: %TARGET%
    pause
    exit /b 1
)
set "ICON=%SystemRoot%\System32\shell32.dll,13"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $dir = '%APP_DIR%'.TrimEnd('\'); $target = '%TARGET%'; $desk = [Environment]::GetFolderPath('Desktop'); $start = [Environment]::GetFolderPath('Programs'); $made = @(); foreach ($path in @((Join-Path $desk 'OTAKU TRADER.lnk'), (Join-Path $start 'OTAKU TRADER.lnk'))) { $sc = $ws.CreateShortcut($path); $sc.TargetPath = $target; $sc.WorkingDirectory = $dir; $sc.WindowStyle = 7; $sc.IconLocation = '%ICON%'; $sc.Description = 'OTAKU TRADER - 자동매매 대시보드'; $sc.Save(); $made += $path }; $made | ForEach-Object { Write-Host ('  바로가기 생성: ' + $_) }"

if errorlevel 1 (
    echo [오류] 바로가기를 만들지 못했습니다. PowerShell 실행 권한을 확인해 주세요.
    pause
    exit /b 1
)

echo.
echo ================================================================
echo   바로가기 설치 완료 — 바탕화면 / 시작메뉴의 "OTAKU TRADER" 아이콘
echo   - 누르면 대시보드가 콘솔 창 없이 기본 브라우저 창으로 열립니다.
echo   - 종료는 화면의 [서버 종료] 버튼을 눌러 주세요.
echo ================================================================
timeout /t 4 /nobreak >nul
exit /b 0
