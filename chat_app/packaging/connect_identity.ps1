# ===========================================================================
#  IntelliBI Chat - CONNECT TO IDENTITY (Office PC). Run via "Connect Chat To Identity.bat".
#  Makes chat's own client key (never shown), gives Identity only its hash (clients.json is copied first), and copies Identity's
#  PUBLIC key for checking chat tickets. Safe to run again (keeps the existing key; add -Rotate to replace it).
# ===========================================================================
param([string]$IdentityApp = '', [switch]$Rotate)
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
$Proj = Split-Path $Root -Parent
$Py   = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) { throw "$Py not found - run 'Install IntelliBI Chat.bat' first." }
if (-not $IdentityApp) { $IdentityApp = Join-Path (Split-Path $Proj -Parent) 'IntelliBI_Identity_Automation\identity_app' }
$a = @((Join-Path $Proj 'tools\setup_chat_credentials.py'), '--identity', $IdentityApp)
if ($Rotate) { $a += '--rotate' }
& $Py @a
if ($LASTEXITCODE) { throw 'Connecting to Identity failed (see above).' }
Write-Host ''
Write-Host 'Done. The chat service reads the new key within a few minutes (or restart it: Restart-ScheduledTask "IntelliBI Chat Server").'
