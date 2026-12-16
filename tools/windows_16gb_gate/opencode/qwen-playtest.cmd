@echo off
if not exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
  >&2 echo qwen-playtest: Python not found at "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
  exit /b 2
)
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -B "%~dp0qwen-playtest.py" %*
exit /b %ERRORLEVEL%
