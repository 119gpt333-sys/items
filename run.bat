@echo off
setlocal
set "APP_DIR=C:\coding\hwpx-item-inspection"
set "WSL_DIR=/mnt/c/coding/hwpx-item-inspection"
set "PORT=8000"

echo [물품검사 조서 HWPX 생성기] 실행 중...
wsl.exe bash -lc "test -f '%WSL_DIR%/app.py'" >nul 2>nul
if errorlevel 1 (
  echo app.py를 찾지 못했습니다: %APP_DIR%
  pause
  exit /b 1
)

wsl.exe bash -lc "cd '%WSL_DIR%' && pkill -f 'uvicorn app:app.*--port %PORT%' >/dev/null 2>&1 || true"
start "HWPX Generator Server" wsl.exe bash -lc "cd '%WSL_DIR%' && uv run --with fastapi --with uvicorn --with jinja2 --with python-multipart --with pillow uvicorn app:app --host 0.0.0.0 --port %PORT%"
start "" cmd /c "timeout /t 5 /nobreak >nul && start "" "http://localhost:%PORT%""
echo 브라우저 주소: http://localhost:%PORT%
echo 이 창은 닫아도 됩니다. 서버 창을 닫으면 앱이 종료됩니다.
pause
