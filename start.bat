@echo off
setlocal
cd /d "%~dp0"

set "UV_CMD=uv"
where uv >nul 2>&1
if errorlevel 1 (
    if exist "%USERPROFILE%\.local\bin\uv.exe" (
        set "PATH=%USERPROFILE%\.local\bin;%PATH%"
    ) else (
        echo Installing uv package manager for Python...
        powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
        if errorlevel 1 (
            echo Failed to install uv. Please install it from https://docs.astral.sh/uv/ and retry.
            pause
            exit /b 1
        )
        set "PATH=%USERPROFILE%\.local\bin;%PATH%"
    )
)

"%UV_CMD%" run python -m viewer
if errorlevel 1 (
    echo.
    echo sCT Validation exited with an error. Check the message above.
    pause
    exit /b 1
)

