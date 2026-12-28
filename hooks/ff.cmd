:; set -f; no() { echo "Force-Field: $1; fail-closed" >&2; [ "$2" = gate ] && [ "$4" = antigravity ] && { echo "{\"decision\":\"deny\",\"reason\":\"Force-Field: $1; fail-closed\"}"; exit 0; }; exit 2; }; D=$(cd "$(dirname "$0")" && pwd); H=$(pwd); O=$IFS; K=; M=; d=$H; while :; do case "$d" in ""|/|/?|?:) break;; esac; case "${HOME:-/}/" in "$d"/*) break;; esac; [ -f "$d/field-manifest.yaml" ] && { M=1; K=$d; }; for f in KILL field-ledger.jsonl; do [ -e "$d/.claude/state/$f" ] && M=1; done; [ -e "$d/.git" ] && K=$d; d=${d%/*}; done; L=; for r in "$H" "$K" "${CLAUDE_PROJECT_DIR:-}" "${CURSOR_PROJECT_DIR:-}" "${DEVIN_PROJECT_DIR:-}" "${FACTORY_PROJECT_DIR:-}" "${DROID_PROJECT_DIR:-}" "${GEMINI_PROJECT_DIR:-}" "${QWEN_PROJECT_DIR:-}" "${GROK_WORKSPACE_ROOT:-}"; do [ -n "$r" ] && r=$(cd "$r" 2>/dev/null && pwd) && case "${HOME:-/}/" in "$r"/*) ;; *) L="$L:$r";; esac; done; IFS=:; for N in python3 python; do for E in $PATH; do case "$E" in /*) ;; *) continue;; esac; for r in $L; do [ -n "$r" ] && case "$E/" in "$r"/*) continue 2;; esac; done; P=$E/$N; [ -f "$P" ] && [ -x "$P" ] && "$P" -E -c "import sys; sys.exit(sys.version_info<(3,9))" >/dev/null 2>&1 && { IFS=$O; "$P" -E -B "$D/../core/bridge/ff_bridge.py" "$@"; R=$?; [ "$1" = gate ] && [ $R -ne 0 ] && { [ $R -ne 2 ] || [ "$3" = antigravity ]; } && no "the gate stopped without an answer" "$@"; exit $R; }; done; done; { [ -n "$M" ] || [ -f "${CLAUDE_PROJECT_DIR:-$H}/field-manifest.yaml" ]; } && no "no Python 3 found" "$@"; exit 0
@echo off
rem One file for POSIX shells (the first line) and cmd.exe (the lines below).
rem Python is taken only from a full path on PATH, never from the current folder, the project or a folder inside
rem either. The project: the outermost folder at or above this one holding .git or field-manifest.yaml (below the
rem home folder and the drive root), and the folders the tool names in its project variables.
setlocal EnableExtensions DisableDelayedExpansion
set "NoDefaultCurrentDirectoryInExePath=1"
rem A variable of this name would hide the real exit code from the lines below.
set "ERRORLEVEL="
set "FFPY="
set "FFARG="
set "FFHOME=%USERPROFILE%\"
set "FFPATH=%PATH:"=%"
set "FFROOT="
set "FFMAN="
set "FFUPS=. .. ..\.. ..\..\.. ..\..\..\.. ..\..\..\..\.. ..\..\..\..\..\.. ..\..\..\..\..\..\.."
set "FFUPS=%FFUPS% ..\..\..\..\..\..\..\.. ..\..\..\..\..\..\..\..\.. ..\..\..\..\..\..\..\..\..\.."
set "FFUPS=%FFUPS% ..\..\..\..\..\..\..\..\..\..\.. ..\..\..\..\..\..\..\..\..\..\..\.."
for %%U in (%FFUPS%) do for %%R in ("%CD%\%%U") do if not "%%~pnxR"=="\" (
  set "FFABOVE="
  for %%V in (%FFUPS%) do for %%H in ("%USERPROFILE%\%%V") do if /i "%%~fH"=="%%~fR" set "FFABOVE=1"
  if not defined FFABOVE (
    if exist "%%~fR\.git" set "FFROOT=%%~fR"
    if exist "%%~fR\field-manifest.yaml" set "FFROOT=%%~fR"
    if exist "%%~fR\field-manifest.yaml" set "FFMAN=1"
    if exist "%%~fR\.claude\state\KILL" set "FFMAN=1"
    if exist "%%~fR\.claude\state\field-ledger.jsonl" set "FFMAN=1"
  )
)
for %%N in (python.exe py.exe python3.exe) do for %%D in ("%FFPATH:;=" "%") do if not defined FFPY if not "%%~D"=="" if /i "%%~D"=="%%~fD" if exist "%%~D\%%N" (
  set "FFDIR=%%~D\"
  set "FFEXE=%%~D\%%N"
  set "FFNAME=%%N"
  setlocal EnableDelayedExpansion
  set "FFIN="
  rem The home folder, or one above it, is not a project: Python installed under it stays usable there.
  if /i "!FFHOME:%CD%\=!"=="!FFHOME!" if /i not "!FFDIR:%CD%\=!"=="!FFDIR!" set "FFIN=1"
  if defined FFROOT if /i not "!FFDIR:%FFROOT%\=!"=="!FFDIR!" set "FFIN=1"
  if defined CLAUDE_PROJECT_DIR if /i not "!FFDIR:%CLAUDE_PROJECT_DIR%\=!"=="!FFDIR!" set "FFIN=1"
  if defined CURSOR_PROJECT_DIR if /i not "!FFDIR:%CURSOR_PROJECT_DIR%\=!"=="!FFDIR!" set "FFIN=1"
  if defined DEVIN_PROJECT_DIR if /i not "!FFDIR:%DEVIN_PROJECT_DIR%\=!"=="!FFDIR!" set "FFIN=1"
  if defined FACTORY_PROJECT_DIR if /i not "!FFDIR:%FACTORY_PROJECT_DIR%\=!"=="!FFDIR!" set "FFIN=1"
  if defined DROID_PROJECT_DIR if /i not "!FFDIR:%DROID_PROJECT_DIR%\=!"=="!FFDIR!" set "FFIN=1"
  if defined GEMINI_PROJECT_DIR if /i not "!FFDIR:%GEMINI_PROJECT_DIR%\=!"=="!FFDIR!" set "FFIN=1"
  if defined QWEN_PROJECT_DIR if /i not "!FFDIR:%QWEN_PROJECT_DIR%\=!"=="!FFDIR!" set "FFIN=1"
  if defined GROK_WORKSPACE_ROOT if /i not "!FFDIR:%GROK_WORKSPACE_ROOT%\=!"=="!FFDIR!" set "FFIN=1"
  if not defined FFIN (
    set "FFARG="
    if /i "!FFNAME!"=="py.exe" set "FFARG=-3"
    "!FFEXE!" !FFARG! -E -c "import sys; sys.exit(sys.version_info<(3,9))" >nul 2>nul
    if not errorlevel 1 (
      for /f "delims=" %%E in ("!FFEXE!") do (endlocal & set "FFPY=%%E")
    ) else (endlocal)
  ) else (endlocal)
)
if defined FFPY if /i "%FFPY:~-7%"=="\py.exe" set "FFARG=-3"
if not defined FFPY if exist "%CD%\field-manifest.yaml" set "FFMAN=1"
set "FFWHY=no Python 3 found"
if not defined FFPY if defined FFMAN goto no
if not defined FFPY exit /b 0
"%FFPY%" %FFARG% -E -B "%~dp0..\core\bridge\ff_bridge.py" %*
set "FFEXIT=%ERRORLEVEL%"
rem Several tools stop a call only on exit code 2: any other failure of Python must not let it run.
set "FFWHY=the gate stopped without an answer"
if "%~1"=="gate" if not "%FFEXIT%"=="0" if not "%FFEXIT%"=="2" goto no
rem Python itself exits with 2 when it cannot open the bridge; the bridge never does so for Antigravity.
if "%~1"=="gate" if "%~3"=="antigravity" if not "%FFEXIT%"=="0" goto no
exit /b %FFEXIT%
:no
echo Force-Field: %FFWHY%; fail-closed 1>&2
rem Antigravity blocks only on exit code 0 with a JSON "deny".
if "%~1"=="gate" if "%~3"=="antigravity" (echo {"decision":"deny","reason":"Force-Field: %FFWHY%; fail-closed"}& exit /b 0)
exit /b 2
