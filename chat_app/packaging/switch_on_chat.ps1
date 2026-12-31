# ===========================================================================
#  IntelliBI Chat - SWITCH ON (Office PC), HRIntel first. Run via "Switch On Chat.bat".   -Off switches it off again.
#  Needs: chat installed ("Install IntelliBI Chat.bat"), Identity running, HRIntel signed in with IntelliBI Sign-in (shadow is enough).
#  Changes (each file is copied first): Identity config.yaml (chat_enabled, chat_apps [hr]) and HRIntel config\chat.json.
#  Then restarts Identity and HRIntel (their watchdogs start them again in ~15 s; people stay signed in to Identity).
#  Nothing in SalesIntel, OperationsIntel or PlacementIntel is touched.   -Probe on|off  = WebSocket proof mode of the chat service.
# ===========================================================================
param([switch]$AllPortals, [switch]$Off, [string]$IdentityApp = '', [string]$HrRoot = '', [ValidateSet('', 'on', 'off')][string]$Probe = '', [switch]$Check)
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
$Proj = Split-Path $Root -Parent
$Py   = Join-Path $Root '.venv\Scripts\python.exe'
$Parent = Split-Path $Proj -Parent
if (-not (Test-Path $Py)) { throw "$Py not found - run 'Install IntelliBI Chat.bat' first." }
if (-not $IdentityApp) { $IdentityApp = Join-Path $Parent 'IntelliBI_Identity_Automation\identity_app' }
if (-not $HrRoot)      { $HrRoot      = Join-Path $Parent 'IntelliBI_HR_Automation\hrintel_app' }
if (-not (Test-Path (Join-Path $IdentityApp 'config.yaml'))) { throw "Identity's config.yaml was not found in $IdentityApp. Nothing was changed." }
if (-not (Test-Path (Join-Path $HrRoot 'hrintel\server.py'))) { throw "HRIntel was not found at $HrRoot. Nothing was changed." }
$Tool  = Join-Path $Proj 'tools\switch_on_chat.py'
$Check_ = Join-Path $Proj 'tools\check_chat_setup.py'

if (-not $Check) {
    $a = @($Tool, '--identity', $IdentityApp, '--hr', $HrRoot, '--chat-app', $Root, '--apply')
    if ($AllPortals) { $a += @('--auto', $Parent) }           # SalesIntel, OperationsIntel and PlacementIntel next to this project, found by their chat_glue.py
    if ($Off) { $a += '--off' }
    if ($Probe) { $a += @('--probe', $Probe) }
    Write-Host ''; Write-Host $(if ($Off) { '[1] Switching chat OFF ...' } else { '[1] Switching chat ON for HRIntel ...' }) -ForegroundColor Cyan
    & $Py @a
    if ($LASTEXITCODE) { throw 'switch_on_chat failed (see above). Nothing else was done.' }

    Write-Host ''; Write-Host '[2] Restarting Identity and HRIntel (their watchdogs start them again) ...' -ForegroundColor Cyan
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { "$($_.CommandLine)" -like '*identity_app*run.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { "$($_.CommandLine)" -like '*hrintel_app*run.py*' -and "$($_.CommandLine)" -notlike '*--demo*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    if ($Probe) { Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { "$($_.CommandLine)" -like '*chat_app*run.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } }
    Start-Sleep -Seconds 50
}

Write-Host ''; Write-Host '[3] Checking ...' -ForegroundColor Cyan
& $Py $Check_ --identity $IdentityApp --hr $HrRoot --chat-app $Root
Write-Host ''
if ($Off) { Write-Host 'Chat is off: the chat button is gone from HRIntel; nothing else changed. Messages already sent are kept.' }
elseif ($AllPortals) { Write-Host 'Chat is on for HRIntel and the portals listed under [1]. RESTART SalesIntel, OperationsIntel and PlacementIntel now (your usual restart): their chat button appears after that. If a line above says FAIL, send me this window.' }
else { Write-Host 'Chat is on for HRIntel. Sign in to HRIntel with IntelliBI Sign-in: a chat button appears in the header. If a line above says FAIL, send me this window.' }
