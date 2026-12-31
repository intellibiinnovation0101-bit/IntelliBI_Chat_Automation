# ===========================================================================
#  IntelliBI Chat - FIRST INSTALLATION on the Office PC (one double-click: "Install IntelliBI Chat.bat")
#  Steps, in order; each one is safe to run again:
#    1. Python environment (.venv) and packages           4. connect to IntelliBI Identity (chat's own key; Identity gets only its hash)
#    2. config.yaml (from config.example.yaml)            5. start-up task (starts at boot, restarted if it stops)
#    3. certificate files present                         6. the internal address https://chat.intellibi.internal
#       (certs\chat.crt/.key + intellibi_root_ca.crt)        (own IP, port 443 forward, firewall, hosts, trust, WebSocket proof)
#  It does NOT touch SalesIntel, OperationsIntel, HRIntel or PlacementIntel and it does NOT switch chat on for anybody:
#  that is the next, separate step ("Switch On Chat.bat"). Until then chat is installed, running and invisible.
# ===========================================================================
param([string]$Ip = '192.168.1.207', [string]$IdentityApp = '')
$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
$Root = Split-Path $Here -Parent                            # chat_app
$Proj = Split-Path $Root -Parent                            # IntelliBI_Chat_Automation
Set-Location $Root
$Venv = Join-Path $Root '.venv'
$Py   = Join-Path $Venv 'Scripts\python.exe'

function Step([string]$m) { Write-Host ''; Write-Host $m -ForegroundColor Cyan }
function Find-Python {
    $cands = @()
    foreach ($n in @('py', 'python')) { $c = Get-Command $n -ErrorAction SilentlyContinue; if ($c) { $cands += , @($c.Source, $(if ($n -eq 'py') { '-3' } else { '' })) } }
    $parent = Split-Path $Proj -Parent
    foreach ($r in @('IntelliBI_HR_Automation', 'IntelliBI_Sales_Automation', 'IntelliBI_Operations_Automation')) {
        $v = Join-Path (Join-Path $parent $r) '.venv\Scripts\python.exe'
        if (Test-Path $v) { $cands += , @($v, '') }
    }
    foreach ($c in $cands) {
        try {
            $args2 = @(); if ($c[1]) { $args2 += $c[1] }; $args2 += @('-c', 'import sys; print(1 if sys.version_info[:2] >= (3, 9) else 0)')
            $o = & $c[0] @args2 2>$null
            if ("$o".Trim() -eq '1') { return $c }
        } catch {}
    }
    return $null
}

Write-Host '=== IntelliBI Chat - installation on this PC ===' -ForegroundColor Green
Write-Host "    Folder: $Root"

Step '[1/6] Python environment ...'
if (-not (Test-Path $Py)) {
    $c = Find-Python
    if (-not $c) { throw 'No Python 3.9+ found on this PC (py / python / the HRIntel environment). Install Python from python.org (tick "Add to PATH") and run this again. Nothing was changed.' }
    $a = @(); if ($c[1]) { $a += $c[1] }; $a += @('-m', 'venv', $Venv)
    & $c[0] @a
    if ($LASTEXITCODE -or -not (Test-Path $Py)) { throw 'Could not create the Python environment (.venv). Nothing else was changed.' }
}
& $Py -m pip install --disable-pip-version-check -q -r (Join-Path $Root 'requirements.txt')
if ($LASTEXITCODE) { throw 'pip could not install the packages (is the PC online?). Run this again when it is.' }
Write-Host '      OK.'

Step '[2/6] config.yaml ...'
$cfg = Join-Path $Root 'config.yaml'
if (-not (Test-Path $cfg)) { Copy-Item (Join-Path $Root 'config.example.yaml') $cfg; Write-Host '      created from config.example.yaml.' }
else { Write-Host '      already there - kept.' }

Step '[3/6] Certificate files ...'
foreach ($f in @('chat.crt', 'chat.key', 'intellibi_root_ca.crt')) {
    if (-not (Test-Path (Join-Path $Root "certs\$f"))) {
        throw "certs\$f is missing. On the Dell run 'Make Chat Certificate (Dell).bat' and carry the 3 files in chat_app\certs to this PC the same way as Identity's certificate package (private Drive, never GitHub). Nothing else was changed."
    }
}
Write-Host '      OK.'

Step '[4/6] Connect to IntelliBI Identity ...'
if (-not $IdentityApp) { $IdentityApp = Join-Path (Split-Path $Proj -Parent) 'IntelliBI_Identity_Automation\identity_app' }
$haveSecret = Test-Path (Join-Path $Root 'credentials\chat_client.secret')
$havePub    = Test-Path (Join-Path $Root 'credentials\identity_public.pem')
if ($haveSecret -and $havePub) { Write-Host '      already connected - kept.' }
elseif (Test-Path (Join-Path $IdentityApp 'credentials\clients.json')) {
    & $Py (Join-Path $Proj 'tools\setup_chat_credentials.py') --identity $IdentityApp
    if ($LASTEXITCODE) { throw 'Connecting to Identity failed (see above).' }
}
else { Write-Warning "IntelliBI Identity was not found at $IdentityApp. Chat will start but nobody can use it until you run 'Connect Chat To Identity.bat' (or give -IdentityApp)." }

Step '[5/6] Automatic start-up ...'
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Here 'install_autostart.ps1')
if ($LASTEXITCODE) { throw 'The start-up task could not be installed (see above).' }

Step '[6/6] Internal address https://chat.intellibi.internal ...'
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Here 'setup_internal_url.ps1') -Ip $Ip
if ($LASTEXITCODE) { throw 'The internal address was not set up (it undid itself; see logs\setup_internal_url.log).' }

Write-Host ''
Write-Host 'DONE. IntelliBI Chat is installed, starts by itself and answers at https://chat.intellibi.internal/ (a WebSocket was accepted).' -ForegroundColor Green
Write-Host 'Nobody sees chat yet. Next: "Switch On Chat.bat" (HRIntel first), then "Setup Chat PC.bat" on each PC that should use it.'
