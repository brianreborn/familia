@echo off
rem familia: Windows launcher for one llama-server node (qodesh). See docs/windows.md (#17).
rem No AVX required: the official ggml-org Windows CPU build picks its CPU backend at
rem runtime and ran on qodesh's Athlon II X2 (SSE only, no AVX) on 2026-10-09.
rem
rem Settings (environment variables, all optional except a model):
rem   FAMILIA_MODELS     models dir   (default: E:\temp\familia\models if E:\temp exists, else %USERPROFILE%\familia\models)
rem   FAMILIA_MODEL      GGUF file name inside FAMILIA_MODELS, or a full path
rem   FAMILIA_RUNTIME    dir holding llama-server.exe (default: %~dp0..\..\runtime)
rem   FAMILIA_PORT       default 9941      FAMILIA_BIND  default 127.0.0.1
rem   FAMILIA_CTX        default 4096      FAMILIA_THREADS default 2
rem   FAMILIA_KV         default q8_0      FAMILIA_EXTRA  extra llama-server args (whitespace-split; cmd metacharacters unsupported)
rem   FAMILIA_API_KEY_FILE  0600 key file (default: %APPDATA%\familia\instances\<port>\api-keys)
rem API key is required on every bind, loopback included (DESIGN.md Security).
rem --tools persistence (scripts/tools_persist.py) is skipped here. Unix
rem familia-start saves and reloads the flag. This file does not.
rem Nothing here edits the graph; values should match the node in graph.yaml.
setlocal EnableExtensions

if not defined FAMILIA_MODELS (
  if exist "E:\temp\" ( set "FAMILIA_MODELS=E:\temp\familia\models" ) else ( set "FAMILIA_MODELS=%USERPROFILE%\familia\models" )
)
if not defined FAMILIA_RUNTIME set "FAMILIA_RUNTIME=%~dp0..\..\runtime"
if not defined FAMILIA_PORT set "FAMILIA_PORT=9941"
if not defined FAMILIA_BIND set "FAMILIA_BIND=127.0.0.1"
if not defined FAMILIA_CTX set "FAMILIA_CTX=4096"
if not defined FAMILIA_THREADS set "FAMILIA_THREADS=2"
if not defined FAMILIA_KV set "FAMILIA_KV=q8_0"

if /i "%~1"=="--help" goto :help
if /i "%~1"=="-h" goto :help
if /i "%~1"=="/?" goto :help
goto :parse_args

:take_host
if "%~2"=="" (
  echo familia: --host needs a value 1>&2
  exit /b 2
)
set "FAMILIA_BIND=%~2"
shift
shift
goto :parse_args

:take_port
if "%~2"=="" (
  echo familia: --port needs a value 1>&2
  exit /b 2
)
set "FAMILIA_PORT=%~2"
shift
shift
goto :parse_args

:take_key_file
if "%~2"=="" (
  echo familia: --api-key-file needs a path 1>&2
  exit /b 2
)
set "FAMILIA_API_KEY_FILE=%~2"
shift
shift
goto :parse_args

:take_key
if "%~2"=="" (
  echo familia: --api-key needs a value 1>&2
  exit /b 2
)
set "FAMILIA_API_KEY_VALUE=%~2"
shift
shift
goto :parse_args

:parse_args
if "%~1"=="" goto :parsed_args
if /i "%~1"=="--host" goto :take_host
if /i "%~1"=="--port" goto :take_port
if /i "%~1"=="--api-key-file" goto :take_key_file
if /i "%~1"=="--api-key" goto :take_key
echo familia: start.bat refuses argv overrides; use --host, --port, --api-key, --api-key-file, or FAMILIA_BIND, FAMILIA_PORT, FAMILIA_API_KEY_FILE, and FAMILIA_EXTRA 1>&2
exit /b 2

:parsed_args
if not defined FAMILIA_MODEL (
  echo familia: set FAMILIA_MODEL to a GGUF in "%FAMILIA_MODELS%" first. Example: set FAMILIA_MODEL=qwen2.5-0.5b-instruct-q4_0.gguf 1>&2
  exit /b 2
)
rem An absolute FAMILIA_MODEL (C:\..., \\server\..., \...) is used as-is; a bare name is
rem resolved inside FAMILIA_MODELS. Never prefix the models dir onto a full path (#17).
set "MODEL=%FAMILIA_MODEL%"
set "M_ABS="
if "%FAMILIA_MODEL:~1,1%"==":" set "M_ABS=1"
if "%FAMILIA_MODEL:~0,1%"=="\" set "M_ABS=1"
if "%FAMILIA_MODEL:~0,1%"=="/" set "M_ABS=1"
if not defined M_ABS set "MODEL=%FAMILIA_MODELS%\%FAMILIA_MODEL%"
if not exist "%MODEL%" (
  echo familia: model not found: "%MODEL%" 1>&2
  exit /b 2
)
rem Licenses before anything runs (docs\licenses.md). FAMILIA_ACCEPT_LICENSES=yes is the non-interactive answer.
where python >nul 2>&1
if not errorlevel 1 (
  python "%~dp0..\licenses.py" gate
  if errorlevel 1 (
    echo familia: licenses not accepted; nothing started. Review: python "%~dp0..\licenses.py" review 1>&2
    exit /b 1
  )
  rem Pinned parts first, all together (scripts\sync_pins.py).
  python "%~dp0..\sync_pins.py" --auto
  if errorlevel 1 (
    echo familia: the pinned parts could not be synced ^(see above^); nothing started 1>&2
    exit /b 1
  )
) else (
  if /i not "%FAMILIA_ACCEPT_LICENSES%"=="yes" (
    echo familia: python not found, so the license review can't run. Install Python 3, or read docs\licenses.md and set FAMILIA_ACCEPT_LICENSES=yes 1>&2
    exit /b 2
  )
)
set "BIN=%FAMILIA_RUNTIME%\llama-server.exe"
if not exist "%BIN%" (
  echo familia: llama-server.exe not found in "%FAMILIA_RUNTIME%" ^(unzip llama-*-bin-win-cpu-x64.zip there^) 1>&2
  exit /b 2
)

if not exist "%FAMILIA_MODELS%\..\logs" mkdir "%FAMILIA_MODELS%\..\logs" >nul 2>&1
set "LOG=%FAMILIA_MODELS%\..\logs\llama-server-%FAMILIA_PORT%.log"
if not defined FAMILIA_API_KEY_FILE if defined API_KEY_FILE set "FAMILIA_API_KEY_FILE=%API_KEY_FILE%"
rem Canonical store is instances\<port>\api-keys (#419). --ensure creates it
rem once (0600) and, when it is missing, copies a legacy api.key or
rem .secrets\api-keys into it. An explicit FAMILIA_API_KEY_FILE / API_KEY_FILE
rem still wins for this launch and is copied into the instance file when that
rem file has no key yet.
if not defined FAMILIA_API_KEY_FILE (
  if defined APPDATA (
    set "FAMILIA_API_KEY_FILE=%APPDATA%\familia\instances\%FAMILIA_PORT%\api-keys"
  ) else (
    set "FAMILIA_API_KEY_FILE=%USERPROFILE%\familia\instances\%FAMILIA_PORT%\api-keys"
  )
)
rem llama-server also reads these when the flags are not on argv; clear them,
rem including LLAMA_ARG_SSL_* and every other LLAMA_ARG_* (same as serve.sh).
set "LLAMA_API_KEY="
for /f "delims==" %%V in ('set LLAMA_ARG_ 2^>nul') do set "%%V="
where python >nul 2>&1
if errorlevel 1 (
  echo familia: python not found, so the API key file cannot be created or checked. Install Python 3. 1>&2
  exit /b 2
)
if defined FAMILIA_API_KEY_VALUE (
  python -c "import os; p=os.environ['FAMILIA_API_KEY_FILE']; os.makedirs(os.path.dirname(p), exist_ok=True); t=p+'.tmp'; fh=open(t,'w',encoding='ascii'); fh.write(os.environ['FAMILIA_API_KEY_VALUE']); fh.close(); os.replace(t,p)"
  if errorlevel 1 (
    echo familia: could not write the API key file 1>&2
    exit /b 2
  )
  set "FAMILIA_API_KEY_VALUE="
)
rem FAMILIA_EXTRA is checked by the guard after --extra-start (no cmd glob).
rem Pass it unquoted so python.exe and llama-server.exe split the same CRT tokens.
rem cmd metacharacters in FAMILIA_EXTRA are unsupported.
python "%~dp0..\bind_auth_guard.py" --ensure -- "%BIN%" -m "%MODEL%" --host "%FAMILIA_BIND%" --port "%FAMILIA_PORT%" --api-key-file "%FAMILIA_API_KEY_FILE%" --extra-start %FAMILIA_EXTRA%
if errorlevel 1 (
  echo familia: auth guard refused this launch ^(API key required on every bind, loopback included^) 1>&2
  exit /b 2
)
echo familia: %BIN% -m "%MODEL%" on %FAMILIA_BIND%:%FAMILIA_PORT% (log %LOG%)
python "%~dp0launch_server.py" "%BIN%" "%MODEL%" "%FAMILIA_BIND%" "%FAMILIA_PORT%" "%FAMILIA_CTX%" "%FAMILIA_THREADS%" "%FAMILIA_KV%" "%LOG%" "%FAMILIA_API_KEY_FILE%" %FAMILIA_EXTRA%
exit /b %ERRORLEVEL%

:help
echo start.bat: start one llama-server node on this Windows machine (settings via FAMILIA_* variables above).
echo Usage: set FAMILIA_MODEL=NAME.gguf ^& scripts\windows\start.bat
echo Overrides: --host VALUE --port VALUE --api-key-file PATH --api-key VALUE
echo Environment FAMILIA_BIND, FAMILIA_PORT, and FAMILIA_API_KEY_FILE still apply when the flag is omitted.
echo Example: set FAMILIA_MODEL=qwen2.5-0.5b-instruct-q4_0.gguf ^& scripts\windows\start.bat
echo Licenses are reviewed first (python scripts\licenses.py review). Menu: familia.cmd
exit /b 0
