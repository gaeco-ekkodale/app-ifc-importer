@echo off
REM Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
REM
REM This file is part of the gaeco platform system.
REM
REM Use of this file is governed by the terms of the license
REM in LICENSE.md at the root of this repository.
REM Unauthorized copying, modification, distribution, or use of this file,
REM via any medium, is strictly prohibited except as expressly permitted
REM under that license.

setlocal enabledelayedexpansion

REM ============================================================
REM start.bat  (repository root)
REM Starts this app locally next to a running gaeco stack and
REM uploads the app's models to the PlatformConfig Server, so the
REM app works with the same models as after a package install.
REM
REM Expects the gaeco stack running locally (start-gaeco.bat in the
REM gaeco repository) with the PlatformConfig Server in local mode.
REM
REM Usage:
REM   start.bat [mode] [channel]
REM     mode     1 = images only, no build
REM              2 = build from local source, then start
REM              3 = build from local source only, start nothing
REM              models  = only upload the models
REM              nobuild = mode 1 with the tags in _docker\.env
REM              demo    = run the app's demo seed once, see below
REM     channel  1 = latest-dev   from the dev branch
REM              2 = latest-test  from the test branch
REM              3 = latest       from the main branch
REM              4 = the tags in _docker\.env
REM   Both arguments are optional; the script asks for whatever is
REM   missing. The channel only applies
REM   to mode 1. Modes 1 and 2 ask for a clean start: stop the app
REM   and delete its data (its named volumes and its bind-mounted
REM   folders below VOLUME_BASE_PATH). Modes 1 and 2 upload the
REM   models after the start.
REM   GAECO_START_PULL and GAECO_START_CLEAN, Y or N, answer the
REM   pull and the clean-start question without asking, e.g. for
REM   a script that starts several apps.
REM
REM The app is _docker\docker-compose.yml plus
REM _docker\docker-compose.override.yml (local ports, build from
REM source). A missing _docker\.env is created from .env.example.
REM
REM The models are the *.ttl (ontologies) and *.guideline files
REM (guidelines) under _docker\gaeco\. They go up in one request:
REM   PUT <PLATFORMCONFIG_URL>/api/apps/<packageId>/models
REM multipart/form-data, one file per form field, named by the
REM file's path below gaeco\. The packageId comes from
REM _docker\manifest.yaml; gaeco stores the models with the package
REM as owner, as an install does. PLATFORMCONFIG_URL defaults to
REM http://localhost:5134. While the stack is still starting, the
REM script waits up to two minutes for the server.
REM
REM Mode demo runs _docker\demo\seed.py once, if the app has one,
REM in python:3.15-slim on the stack's network gaeco-local: with
REM the helper gaeco_demo of the gaeco repository (demodata\lib) on
REM PYTHONPATH and the packages of _docker\demo\requirements.txt, if
REM there is one. Its environment is the app's _docker\.env and
REM then the stack's values, taken from the .env of the gaeco
REM repository that start-gaeco.bat writes (see :demo_env_write).
REM GAECO_EXT_DIR is the gaeco repository; unset, ..\gaeco and then
REM ..\gaeco-ext next to this repository. GAECO_DEMO_ENV_FILE, if
REM set, names a ready file with the stack's values instead. The
REM exit code is the seed's. Without a seed.py it prints so and
REM exits 0.
REM
REM NOTE: this file must keep CRLF line endings. cmd.exe runs
REM LF-only batch files unreliably; .gitattributes pins them.
REM ============================================================

set "DOCKER_DIR=%~dp0_docker"
set "MODELS_DIR=%~dp0_docker\gaeco"
set "DC=docker compose -f "%DOCKER_DIR%\docker-compose.yml" -f "%DOCKER_DIR%\docker-compose.override.yml""
if not defined PLATFORMCONFIG_URL set "PLATFORMCONFIG_URL=http://localhost:5134"

REM === Arguments ===
set "MODE=%~1"
set "CHANNEL=%~2"
set "DO_PULL="
set "CLEAN="
if /i not "!MODE!"=="nobuild" goto nobuild_done
set "MODE=1"
set "CHANNEL=4"
:nobuild_done
if "!MODE!"=="" goto mode_given
if /i "!MODE!"=="models" goto mode_given
if /i "!MODE!"=="demo" goto mode_given
if "!MODE!"=="1" goto mode_given
if "!MODE!"=="2" goto mode_given
if "!MODE!"=="3" goto mode_given
goto usage
:mode_given

REM === packageId from the manifest ===
set "PACKAGE_ID="
for /f "usebackq tokens=1,* delims=: " %%A in ("%DOCKER_DIR%\manifest.yaml") do (
  if "%%A"=="packageId" set "PACKAGE_ID=%%B"
)
if not defined PACKAGE_ID (
  echo ERROR: no packageId in _docker\manifest.yaml.
  goto fail
)
set "PACKAGE_ID=%PACKAGE_ID:"=%"
echo Package     : %PACKAGE_ID%

if /i "!MODE!"=="models" goto models
if /i "!MODE!"=="demo" goto demo

REM === Start the app ===
docker info >nul 2>&1
if errorlevel 1 (
  echo ERROR: Docker is not running. Start Docker Desktop, then run start.bat again.
  goto fail
)

REM _docker\.env is git-ignored; .env.example holds working local values.
if exist "%DOCKER_DIR%\.env" goto env_ok
if not exist "%DOCKER_DIR%\.env.example" (
  echo ERROR: neither _docker\.env nor _docker\.env.example found.
  goto fail
)
copy /y "%DOCKER_DIR%\.env.example" "%DOCKER_DIR%\.env" >nul
echo Created     : _docker\.env from .env.example - check its values, see README.md
:env_ok
echo.

REM === Mode ===
REM The menu text avoids ( ) and & on purpose: these lines sit inside an if-block,
REM where cmd needs them escaped and one missed escape breaks the whole block.
if "!MODE!"=="" (
  echo Please choose startup mode:
  echo   [1] Images only   - use existing or pulled images, no build
  echo   [2] Build + start - rebuild images from local source, then start
  echo   [3] Build only    - rebuild images from local source, start nothing
  set /p MODE=Enter 1, 2 or 3:
)
if "!MODE!"=="1" goto mode_ok
if "!MODE!"=="2" goto mode_ok
if "!MODE!"=="3" goto mode_ok
echo.
echo ERROR: invalid startup mode "!MODE!" - expected 1, 2 or 3.
goto fail
:mode_ok
echo.

REM === Image channel (mode 1) ===
REM The CD pipelines move one tag per branch: latest-dev, latest-test and latest
REM (main). A channel overrides every *_TAG variable of _docker\.env; exported
REM into the environment, it wins over the .env that compose reads.
if not "!MODE!"=="1" goto channel_done
if "!CHANNEL!"=="" (
  echo Please choose the image channel:
  echo   [1] latest-dev  - tip of the dev branch
  echo   [2] latest-test - tip of the test branch
  echo   [3] latest      - tip of the main branch
  echo   [4] as set      - the tags in _docker\.env
  set /p CHANNEL=Enter 1, 2, 3 or 4:
)
if "!CHANNEL!"=="4" goto channel_done
set "IMAGE_TAG="
if "!CHANNEL!"=="1" set "IMAGE_TAG=latest-dev"
if "!CHANNEL!"=="2" set "IMAGE_TAG=latest-test"
if "!CHANNEL!"=="3" set "IMAGE_TAG=latest"
if not defined IMAGE_TAG (
  echo.
  echo ERROR: invalid channel "!CHANNEL!" - expected 1, 2, 3 or 4.
  goto fail
)
set "ENV_IMAGE_BASE="
for /f "usebackq eol=# tokens=1* delims==" %%A in ("%DOCKER_DIR%\.env") do (
  if /i "%%A"=="IMAGE_BASE_PATH" set "ENV_IMAGE_BASE=%%B"
)
if /i "!ENV_IMAGE_BASE!"=="local" (
  echo.
  echo ERROR: _docker\.env sets IMAGE_BASE_PATH=local: these images are built here, not pulled.
  echo        Choose channel 4 or mode 2, or set IMAGE_BASE_PATH to the registry.
  goto fail
)
for /f "usebackq eol=# tokens=1 delims==" %%A in ("%DOCKER_DIR%\.env") do (
  set "VAR=%%A"
  if /i "!VAR:~-4!"=="_TAG" set "%%A=!IMAGE_TAG!"
)
echo Image channel: !IMAGE_TAG!
echo.
REM These tags move, so an image in the local cache can be outdated. A failed pull
REM (registry unreachable, login expired) must not stop an otherwise working start.
if not defined GAECO_START_PULL goto pull_ask
set "DO_PULL=%GAECO_START_PULL%"
echo Pull the !IMAGE_TAG! images now? !DO_PULL! - from GAECO_START_PULL
goto pull_asked
:pull_ask
set /p DO_PULL=Pull the !IMAGE_TAG! images now? (Y/N):
:pull_asked
echo.
:channel_done

REM === Clean start? ===
REM Every prompt is answered before the first long-running step, so a build or a
REM pull never stops halfway waiting for input. Mode 3 starts nothing and touches
REM no data, so it is not asked.
if "!MODE!"=="3" goto clean_asked
if not defined GAECO_START_CLEAN goto clean_ask
set "CLEAN=%GAECO_START_CLEAN%"
echo Clean start? Stop the app and delete its data? !CLEAN! - from GAECO_START_CLEAN
goto clean_answered
:clean_ask
echo WARNING: A clean start deletes ALL data of this app - its databases, files, etc.
set /p CLEAN=Clean start? Stop the app and delete its data? (Y/N):
:clean_answered
echo.
:clean_asked

REM === Pull (mode 1, if asked for) ===
if /i not "!DO_PULL!"=="Y" goto pull_done
echo Pulling the !IMAGE_TAG! images...
%DC% pull
if errorlevel 1 (
  echo WARNING: pull failed. Continuing with the images already in the local cache.
  echo          If this is an auth error, log in to the registry of IMAGE_BASE_PATH (docker login).
)
echo.
:pull_done

REM === Build (modes 2 and 3) ===
if "!MODE!"=="1" goto build_done
echo Building the images from local source...
%DC% build
if errorlevel 1 (
  echo.
  echo ERROR: the image build failed. See the output above.
  goto fail
)
echo Images built.
if not "!MODE!"=="3" goto build_done
echo No container was started. Run start.bat 1 4 to start the app from these images.
exit /b 0
:build_done

REM === Clean start, if asked for ===
REM Deletes the app's named volumes and every bind-mounted folder or file below
REM VOLUME_BASE_PATH - never VOLUME_BASE_PATH itself, which other stacks may share,
REM and nothing outside it, such as configuration files of the repository.
if /i not "!CLEAN!"=="Y" goto clean_done
echo Stopping the app and deleting its data...
%DC% down --volumes --remove-orphans
if errorlevel 1 (
  echo ERROR: the app could not be stopped. See the output above.
  goto fail
)
set "APP_VOLUME_BASE=%VOLUME_BASE_PATH%"
if defined APP_VOLUME_BASE goto volume_base_known
for /f "usebackq eol=# tokens=1* delims==" %%A in ("%DOCKER_DIR%\.env") do (
  if /i "%%A"=="VOLUME_BASE_PATH" set "APP_VOLUME_BASE=%%B"
)
:volume_base_known
if not defined APP_VOLUME_BASE (
  echo No VOLUME_BASE_PATH: no bind-mounted data to delete.
  goto clean_done
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference = 'Stop'; $d = $env:DOCKER_DIR; $v = $env:APP_VOLUME_BASE; if (-not [IO.Path]::IsPathRooted($v)) { $v = Join-Path $d $v }; $base = [IO.Path]::GetFullPath($v).TrimEnd('\') + '\'; $config = docker compose -f ($d + '\docker-compose.yml') -f ($d + '\docker-compose.override.yml') config --format json | Out-String | ConvertFrom-Json; $paths = $config.services.PSObject.Properties | ForEach-Object { $_.Value.volumes } | Where-Object { $_.type -eq 'bind' -and $_.source.StartsWith($base, [StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { $_.source } | Sort-Object -Unique; foreach ($p in $paths) { if (Test-Path -LiteralPath $p) { Write-Host ('Deleting   : ' + $p); Remove-Item -LiteralPath $p -Recurse -Force } }"
if errorlevel 1 (
  echo ERROR: deleting the app's data failed. See the output above.
  goto fail
)
echo App data deleted.
:clean_done
echo.

echo Starting the app...
%DC% up -d --no-build --remove-orphans
if errorlevel 1 (
  echo.
  echo ERROR: the app did not start. See the output above.
  if "!MODE!"=="1" echo        Without local images, run start.bat 2 to build them.
  goto fail
)
echo App started.

REM === Upload the models ===
:models
echo.
if not exist "%MODELS_DIR%\" (
  echo No models: the package has no _docker\gaeco folder, nothing to upload.
  goto done
)
where curl.exe >nul 2>&1
if errorlevel 1 (
  echo ERROR: curl.exe not found. It ships with Windows 10 and later.
  goto fail
)

REM One -F per file: the field name is the path below gaeco\ with
REM forward slashes, and curl reads the file by that same relative path.
set "FORMS="
set "COUNT=0"
pushd "%MODELS_DIR%"
for /r %%F in (*.ttl *.guideline) do call :add_model "%%F"
popd
if "%COUNT%"=="0" (
  echo No models: _docker\gaeco holds no *.ttl or *.guideline file.
  goto done
)

set "URL=%PLATFORMCONFIG_URL%/api/apps/%PACKAGE_ID%/models"
set "OUT=%TEMP%\gaeco-models-%PACKAGE_ID%"
echo Uploading %COUNT% model file(s) to %URL%
set "TRIES=0"

:upload_try
pushd "%MODELS_DIR%"
curl.exe -sS -X PUT %FORMS% --connect-timeout 5 -o "%OUT%.body" -w "%%{http_code}" "%URL%" >"%OUT%.status" 2>"%OUT%.err"
set "CURL_EXIT=%ERRORLEVEL%"
popd
REM 7 = refused, 28 = connect timeout, 52/56 = connection dropped:
REM the server is not up yet. Retry every 5 s for two minutes.
if "%CURL_EXIT%"=="7" goto upload_wait
if "%CURL_EXIT%"=="28" goto upload_wait
if "%CURL_EXIT%"=="52" goto upload_wait
if "%CURL_EXIT%"=="56" goto upload_wait
if not "%CURL_EXIT%"=="0" goto upload_curl_failed

set "HTTP_STATUS="
set /p HTTP_STATUS=<"%OUT%.status"
if "%HTTP_STATUS%"=="200" goto upload_ok
echo.
echo ERROR: the PlatformConfig Server refused the models with HTTP %HTTP_STATUS%.
if "%HTTP_STATUS%"=="400" echo        A model did not pass the check.
if "%HTTP_STATUS%"=="409" echo        A model did not pass the check, e.g. it belongs to another owner.
if "%HTTP_STATUS%"=="404" echo        The server is not in local mode; it takes local uploads only in Development.
if "%HTTP_STATUS%"=="502" echo        Passing a model on to the Ontology or Guideline Service failed.
echo.
type "%OUT%.body"
echo.
goto fail

:upload_wait
set /a TRIES+=1
if %TRIES% GEQ 24 goto upload_timeout
if %TRIES%==1 echo Waiting for the PlatformConfig Server at %PLATFORMCONFIG_URL% ...
REM ping instead of timeout: timeout fails without a console window.
ping -n 6 127.0.0.1 >nul
goto upload_try

:upload_timeout
echo.
echo ERROR: no answer from the PlatformConfig Server at %PLATFORMCONFIG_URL% within two minutes.
echo        Start the gaeco stack first: start-gaeco.bat in the gaeco repository.
type "%OUT%.err"
goto fail

:upload_curl_failed
echo.
echo ERROR: the upload failed, curl exit code %CURL_EXIT%.
type "%OUT%.err"
goto fail

:upload_ok
echo Models uploaded: %COUNT% file(s), owner package %PACKAGE_ID%.
goto done

REM === Demo data (mode demo) ===
REM The seed is a python:3.15-slim container on the stack's network; see the header.
:demo
if exist "%DOCKER_DIR%\demo\seed.py" goto demo_found
echo No demo data: the app has no _docker\demo\seed.py.
exit /b 0
:demo_found
if defined GAECO_EXT_DIR goto demo_repo_set
set "GAECO_EXT_DIR=%~dp0..\gaeco"
if not exist "%GAECO_EXT_DIR%\demodata\lib\gaeco_demo.py" set "GAECO_EXT_DIR=%~dp0..\gaeco-ext"
:demo_repo_set
for %%I in ("%GAECO_EXT_DIR%") do set "GAECO_EXT_DIR=%%~fI"
if exist "%GAECO_EXT_DIR%\demodata\lib\gaeco_demo.py" goto demo_lib_ok
echo ERROR: no demodata\lib\gaeco_demo.py in %GAECO_EXT_DIR%.
echo        Set GAECO_EXT_DIR to the gaeco repository.
exit /b 1
:demo_lib_ok
REM The environment file holds secrets: written, never printed, deleted after the run.
set "DEMO_ENV=%GAECO_DEMO_ENV_FILE%"
set "DEMO_ENV_OWN="
if defined DEMO_ENV goto demo_env_ok
set "STACK_ENV=%GAECO_EXT_DIR%\.env"
if exist "%STACK_ENV%" goto demo_env_write
echo ERROR: no .env in %GAECO_EXT_DIR%.
echo        Start the gaeco stack first: start-gaeco.bat in the gaeco repository.
exit /b 1
:demo_env_write
REM The stack's values under the names of gaeco_demo, as the gaeco repository's
REM docker-compose-files\demodata.yml passes them; the services under the host names
REM of its stack. DEMO_ADMIN_USER, DEMO_ADMIN_PASSWORD and DEMO_USE_CASE win when set
REM (default admin, GAECO_ADMIN_PASSWORD and DEMO_USE_CASE of the .env, Demo).
REM The prefix S_ keeps the .env from replacing a variable of this script; an empty
REM value leaves its variable unset.
for /f "usebackq eol=# tokens=1* delims==" %%A in ("%STACK_ENV%") do set "S_%%A=%%B"
if not defined DEMO_ADMIN_USER set "DEMO_ADMIN_USER=admin"
if not defined DEMO_ADMIN_PASSWORD set "DEMO_ADMIN_PASSWORD=!S_GAECO_ADMIN_PASSWORD!"
if not defined DEMO_USE_CASE set "DEMO_USE_CASE=!S_DEMO_USE_CASE!"
if not defined DEMO_USE_CASE set "DEMO_USE_CASE=Demo"
set "DEMO_MISSING="
for %%V in (KEYCLOAK_BACKEND_URL KEYCLOAK_REALM KAFKA_ADDRESS KEYCLOAK_PLUGINHOST_CLIENT_CLIENT_ID KEYCLOAK_PLUGINHOST_SERVER_CLIENT_ID KEYCLOAK_PLUGINHOST_SERVER_CLIENT_SECRET) do if not defined S_%%V set "DEMO_MISSING=!DEMO_MISSING! %%V"
if not defined DEMO_ADMIN_PASSWORD set "DEMO_MISSING=!DEMO_MISSING! GAECO_ADMIN_PASSWORD"
if not defined DEMO_MISSING goto demo_env_values
echo ERROR: not set in %STACK_ENV%:!DEMO_MISSING!
echo        Compare it with the .env.example of the gaeco repository.
exit /b 1
:demo_env_values
set "DEMO_ENV=%TEMP%\gaeco-demo-%PACKAGE_ID%-%RANDOM%.env"
set "DEMO_ENV_OWN=Y"
> "!DEMO_ENV!" (
  echo KEYCLOAK_BACKEND_URL=!S_KEYCLOAK_BACKEND_URL!
  echo KEYCLOAK_REALM=!S_KEYCLOAK_REALM!
  echo KAFKA_ADDRESS=!S_KAFKA_ADDRESS!
  echo KAFKA_TOKEN_ENDPOINT=!S_KEYCLOAK_BACKEND_URL!/realms/!S_KEYCLOAK_REALM!/protocol/openid-connect/token
  echo KEYCLOAK_PLUGINHOST_CLIENT_CLIENT_ID=!S_KEYCLOAK_PLUGINHOST_CLIENT_CLIENT_ID!
  echo KEYCLOAK_PLUGINHOST_SERVER_CLIENT_ID=!S_KEYCLOAK_PLUGINHOST_SERVER_CLIENT_ID!
  echo KEYCLOAK_PLUGINHOST_SERVER_CLIENT_SECRET=!S_KEYCLOAK_PLUGINHOST_SERVER_CLIENT_SECRET!
  echo PLATFORMCONFIG_URL=http://platformconfig-server
  echo USECASE_URL=http://usecase-server
  echo DEMO_ADMIN_USER=!DEMO_ADMIN_USER!
  echo DEMO_ADMIN_PASSWORD=!DEMO_ADMIN_PASSWORD!
  echo DEMO_USE_CASE=!DEMO_USE_CASE!
)
if errorlevel 1 (
  echo ERROR: could not write !DEMO_ENV!.
  del /q "!DEMO_ENV!" >nul 2>&1
  exit /b 1
)
:demo_env_ok
set "APP_ENV_ARG="
if exist "%DOCKER_DIR%\.env" set APP_ENV_ARG=--env-file "%DOCKER_DIR%\.env"
echo Running the demo seed _docker\demo\seed.py ...
docker run --rm --network gaeco-local !APP_ENV_ARG! --env-file "!DEMO_ENV!" -e PYTHONPATH=/demo-lib -e PYTHONDONTWRITEBYTECODE=1 -v "%DOCKER_DIR%\demo:/demo:ro" -v "%GAECO_EXT_DIR%\demodata\lib:/demo-lib:ro" -w /demo python:3.15-slim sh -c "set -e; if [ -f requirements.txt ]; then pip install --quiet --disable-pip-version-check --root-user-action=ignore -r requirements.txt; fi; exec python -u seed.py"
set "DEMO_EXIT=!ERRORLEVEL!"
if defined DEMO_ENV_OWN del /q "!DEMO_ENV!" >nul 2>&1
echo.
if "!DEMO_EXIT!"=="0" (
  echo Demo data loaded.
) else (
  echo ERROR: the demo seed failed with exit code !DEMO_EXIT!. See the output above.
)
exit /b !DEMO_EXIT!

:done
if defined OUT del /q "%OUT%.body" "%OUT%.status" "%OUT%.err" >nul 2>&1
exit /b 0

REM Single failure exit. The pause keeps the window open when the
REM script was started by double-click.
:fail
if defined OUT del /q "%OUT%.body" "%OUT%.status" "%OUT%.err" >nul 2>&1
echo.
pause
exit /b 1

:usage
echo Usage: start.bat [mode] [channel]
echo   mode     1 = images only, no build
echo            2 = build from local source, then start
echo            3 = build from local source only, start nothing
echo            models = only upload the models
echo            nobuild = mode 1 with the tags in _docker\.env
echo            demo = run the demo seed _docker\demo\seed.py once
echo   channel  1 = latest-dev, 2 = latest-test, 3 = latest, 4 = the tags in _docker\.env
echo            mode 1 only
echo   Missing arguments are asked for. Modes 1 and 2 ask for a clean start.
echo   GAECO_START_PULL and GAECO_START_CLEAN, Y or N, answer the pull and
echo   the clean-start question without asking.
exit /b 1

REM Adds one model file to FORMS. %1 = its absolute path below the
REM current directory, which is _docker\gaeco.
:add_model
if /i not "%~x1"==".ttl" if /i not "%~x1"==".guideline" exit /b 0
set "MODEL=%~1"
call set "MODEL=%%MODEL:%CD%\=%%"
set "MODEL=%MODEL:\=/%"
set "FORMS=%FORMS% -F "%MODEL%=@%MODEL%""
set /a COUNT+=1
exit /b 0
