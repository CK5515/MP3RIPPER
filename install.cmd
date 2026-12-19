@echo off
setlocal
set "SCRIPT=%TEMP%\ytmp3-install-%RANDOM%.ps1"
curl.exe -fsSL "https://raw.githubusercontent.com/CK5515/YouTube_To_Mp3_Converter/master/install.ps1" -o "%SCRIPT%"
if errorlevel 1 (
    echo Failed to download install.ps1. Check your internet connection.
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%" %*
set "RC=%ERRORLEVEL%"
del "%SCRIPT%" >nul 2>&1
exit /b %RC%
