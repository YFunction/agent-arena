@echo off
rem go.bat - one-click pipeline for this repo. Thin wrapper around scripts\one.py.
rem
rem   go.bat                 full run: content gate -> packet check -> one full test run
rem   go.bat gate            only the pre-push content gate (seconds)
rem   go.bat docs            only "is the review packet still true to the repo" (seconds)
rem   go.bat test            only the full test suite
rem   go.bat pack            force-regenerate the review packet, then self-check
rem   go.bat /nopause ...    unattended: no key prompt, exit code carries the verdict
rem
rem Why this exists: the manual chain needs four things right every time - a FRESH
rem PYTEST_DEBUG_TEMPROOT (a reused one makes pytest's teardown get blocked by the
rem sandbox bulk-delete guard, which prints SystemExit(1) and buries the summary
rem line), the exact -n 4 --dist loadfile wording the review packet records, the
rem output redirected to a file, and the knowledge of WHEN the packet must be
rem regenerated. scripts\one.py owns all four; this file only finds an interpreter.
rem
rem ASCII-only on purpose: cmd.exe parses UTF-8 CJK bytes as GBK and can turn them
rem into redirections, which has already created stray files in this repo. The
rem Python side prints UTF-8, so the console code page is switched below.

setlocal
chcp 65001 >nul
cd /d "%~dp0"

rem Split /nopause out of the argument list: it is ours, not one.py's.
set ARGS=
set NOPAUSE=0
for %%A in (%*) do (
    if /i "%%A"=="/nopause" (
        set NOPAUSE=1
    ) else (
        set ARGS=%ARGS% %%A
    )
)

rem --- interpreter discovery (same rule as verify.bat) ----------------------
rem A fresh collaborator follows README and gets .venv\Scripts\python.exe.
rem Hard-coding one author's machine path made every check red elsewhere.
set PY=
if exist ".venv\Scripts\python.exe" set PY=".venv\Scripts\python.exe"
if not defined PY if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" set PY="%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
if not defined PY set PY=python

rem Early, plain-ASCII failure beats a traceback 3 frames deep in yaml import.
rem xdist is deliberately NOT in this list: it is optional (absent => one.py falls
rem back to a serial run), and requirements.txt does not pin it. Demanding it here
rem would turn a working install into a hard failure.
%PY% -c "import pytest, fsrs, yaml, jsonschema, jmespath" >nul 2>&1
if errorlevel 1 (
    echo ERROR: the Python at %PY% cannot import the test dependencies.
    echo        Fix:  python -m venv .venv
    echo        Then: .venv\Scripts\python.exe -m pip install -r requirements.txt
    if not defined NOPAUSE pause
    exit /b 1
)

%PY% scripts\one.py %ARGS%
set RC=%ERRORLEVEL%

echo.
rem Double-click users get no stage argument and need the window to stay open;
rem command-line users already see the output and want their prompt back.
if not "%ARGS%"=="" goto END
if "%NOPAUSE%"=="1" goto END
if not "%RC%"=="0" echo RESULT: FAILED - read the [!!] line above.
pause

:END
endlocal & exit /b %RC%
