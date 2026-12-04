@echo off
chcp 65001 > nul
setlocal enabledelayedexpansion

title toss자동매매 (ALPHA SHIELD v3.4) - PC 엔진

cd /d "%~dp0"

echo ========================================================
echo  🚀 toss자동매매 (ALPHA SHIELD v3.4) PC 실행기
echo ========================================================

:: 1. 가상환경 확인
if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else (
    set "PYTHON_EXE=python"
)

:: 2. .env 파일 확인
if not exist ".env" (
    echo.
    echo ❌ [오류] .env 파일이 없습니다!
    echo    .env.example 파일을 복사하여 .env 를 만들고 토스 API 키를 입력해주세요.
    echo.
    pause
    exit /b 1
)

:: 3. GitHub 최신 버전 자동 동기화
if exist ".git" (
    echo 🔄 GitHub 최신 버전 확인 중...
    git pull --ff-only origin main
    if errorlevel 1 (
        echo ⚠️  git pull을 건너뛰었습니다 ^(로컬 변경 또는 오프라인 상태^)
    )
)

:: 4. state 디렉터리 및 ARMED 파일 확인
if not exist "state" mkdir state
if not exist "logs" mkdir logs

if not exist "state\ARMED" (
    echo ⚠️  [알림] state\ARMED 파일이 없어 생성합니다. (실주문 이중 락 해제)
    type nul > "state\ARMED"
)

:: 4. 브라우저 대시보드 자동 열기 (2초 뒤)
start "" cmd /c "timeout /t 2 /nobreak > nul & start http://127.0.0.1:8080/performance"

:: 5. 실전 매매 및 웹 서버 시작
echo.
echo 🟢 자동매매 봇과 웹 대시보드를 시작합니다 (포트: 8080)...
echo    브라우저가 곧 자동으로 열립니다.
echo    종료하려면 이 창에서 Ctrl + C 를 누르세요.
echo ========================================================
echo.

set "PYTHONPATH=%~dp0src"
"%PYTHON_EXE%" -m alpha_shield --mode live --web --auto-start --port 8080

pause
