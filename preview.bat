@echo off
rem preview.bat - double-click to see the product in a browser.
rem
rem   preview.bat              start the server, open a session, open the browser
rem   preview.bat --no-demo    same, but do not pre-submit a demo answer
rem   preview.bat --no-open    print the four URLs only
rem   preview.bat --port 9000  use another port (falls back to any free port)
rem
rem What this replaces: five manual steps (pick a db path OUTSIDE the repo, invent an
rem admin token, start the server, mint a session, paste the token into the URL) plus
rem four tool calls and a submit before the report page has anything to show.
rem scripts\preview.py owns all of it; this file only finds an interpreter.
rem
rem ASCII-only on purpose: cmd.exe parses UTF-8 CJK bytes as GBK and can turn them
rem into redirections. The Python side prints UTF-8, so switch the console code page.

setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem Prefer the project venv, then the shared Agent Arena workspace venv.
set PY=
if exist ".venv\Scripts\python.exe" set PY=".venv\Scripts\python.exe"
if not defined PY if exist "..\.venv-agent-arena\Scripts\python.exe" set PY="..\.venv-agent-arena\Scripts\python.exe"
if not defined PY if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set PY="%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
if not defined PY set PY=python

%PY% -c "import fsrs, yaml, jsonschema, jmespath" >nul 2>&1
if errorlevel 1 (
    echo ERROR: the Python at %PY% cannot import the runtime dependencies.
    echo        Fix:  python -m venv .venv
    echo        Then: .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

%PY% scripts\preview.py %*
set RC=%ERRORLEVEL%

echo.
if not "%RC%"=="0" echo RESULT: failed - read the message above.
if not "%RC%"=="0" pause
endlocal & exit /b %RC%
