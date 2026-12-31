# ===========================================================================
#  IntelliBI Chat - STAFF PC SET-UP (one line in the hosts file). Run via "Setup Chat PC.bat" (asks for administrator permission).
#  Adds   <address>  chat.intellibi.internal   so this PC can open chat. Nothing else is changed; the IntelliBI Internal Root CA is
#  already trusted on every PC that ran 'Setup IntelliBI Sign-in PC.bat' (the same certificate authority signs chat's certificate).
#  Undo:  powershell -ExecutionPolicy Bypass -File setup_chat_pc.ps1 -Remove
# ===========================================================================
param([string]$ServerIP = '192.168.1.207', [switch]$Remove, [string]$HostsFile = '', [switch]$NoCheck)
$ErrorActionPreference = 'Stop'
$Name = 'chat.intellibi.internal'
$Tag  = '# IntelliBI Chat'
$Real = -not $HostsFile
if ($Real) { $HostsFile = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts' }
if ($ServerIP -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { throw "'$ServerIP' is not an IPv4 address. Nothing was changed." }

$lines = @(); if (Test-Path $HostsFile) { $lines = @(Get-Content -Path $HostsFile -Encoding ASCII) }
$pattern = '^\s*[0-9a-fA-F:.]+\s+' + [regex]::Escape($Name) + '(\s|$)'
$kept = @($lines | Where-Object { $_ -notmatch $pattern })
if ($Remove) { $new = $kept } else { $new = $kept + "$ServerIP`t$Name`t$Tag" }
$bak = "$HostsFile.intellibi-chat.bak"
if ($Real -and -not (Test-Path $bak) -and (Test-Path $HostsFile)) { Copy-Item $HostsFile $bak -ErrorAction SilentlyContinue }
$fi = Get-Item -LiteralPath $HostsFile -Force -ErrorAction SilentlyContinue
if ($fi -and $fi.IsReadOnly) { $fi.IsReadOnly = $false }
$last = ''
for ($i = 1; $i -le 6; $i++) {
    try { [System.IO.File]::WriteAllText($HostsFile, (($new) -join "`r`n") + "`r`n", [System.Text.Encoding]::ASCII); $last = ''; break }
    catch { $last = $_.Exception.Message; Start-Sleep -Seconds 2 }
}
if ($last) { throw "Could not write $HostsFile ($last). Usually the antivirus 'hosts file protection' - pause it for a minute and run this again." }
if ($Real) { ipconfig /flushdns | Out-Null }
if ($Remove) { Write-Host "Removed $Name from the hosts file."; return }
Write-Host "$Name -> $ServerIP (hosts file)."
if ($NoCheck -or -not $Real) { return }
try {
    $r = Invoke-WebRequest -Uri "https://$Name/healthz" -UseBasicParsing -TimeoutSec 15
    $j = $r.Content | ConvertFrom-Json
    if ($j.app -eq 'IntelliBI Chat') { Write-Host "OK - https://$Name/ answers as IntelliBI Chat $($j.version) with a valid certificate." -ForegroundColor Green }
    else { Write-Host "It answered, but not as IntelliBI Chat (app: $($j.app)) - is $ServerIP the chat address?" -ForegroundColor Yellow }
} catch { Write-Host "NOT OK - https://$Name/ does not answer from this PC yet: $($_.Exception.Message)" -ForegroundColor Yellow }
