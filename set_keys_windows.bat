@echo off
chcp 65001 >nul
setlocal
title 한투 모의투자 키 설정 (한 번만)

echo ================================================================
echo  한투 모의투자 키를 Windows 사용자 환경변수에 저장합니다.
echo  - 입력한 값은 화면에 보이지만, 어떤 파일에도 저장되지 않습니다.
echo  - 저장 후에는 이 창을 닫고 새 창에서 봇을 실행하세요.
echo  - 키는 한투 API 포털(apiportal.koreainvestment.com)
echo    "내 API 신청 현황"에서 확인/재발급할 수 있습니다.
echo ================================================================
echo.
echo 1) 모의투자 App Key
set /p APPKEY=   앱키: 
echo 2) 모의투자 App Secret
set /p APPSEC=   앱시크릿: 
echo 3) 모의계좌번호 (예: 50123456-01)
set /p ACCOUNT=   계좌번호: 

if "%APPKEY%"=="" goto empty
if "%APPSEC%"=="" goto empty
if "%ACCOUNT%"=="" goto empty

setx KIS_PAPER_APP_KEY "%APPKEY%" >nul
setx KIS_PAPER_APP_SECRET "%APPSEC%" >nul
setx KIS_PAPER_ACCOUNT "%ACCOUNT%" >nul

echo.
echo 저장했습니다. 이 창을 닫고 새 창에서 check_connection.bat 을 실행해 확인하세요.
echo (화면에 남은 값을 지우려면 창을 닫으면 됩니다)
echo.
pause
exit /b 0

:empty
echo.
echo [안내] 빈 값이 있어 저장하지 않았습니다. 다시 실행해 주세요.
echo.
pause
exit /b 1
