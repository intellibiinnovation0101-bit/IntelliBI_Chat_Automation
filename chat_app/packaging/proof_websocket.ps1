# ===========================================================================
#  IntelliBI Chat - WEBSOCKET PROOF over the real network path (Office PC). Run via "Chat WebSocket Proof.bat".
#  Turns the harmless echo socket on (probe_enabled), restarts ONLY the chat service, opens wss://chat.intellibi.internal/ws/probe
#  and keeps it open for 2 minutes with a small exchange every 25 s (like real chat), prints PASS/FAIL, then turns the echo socket
#  off again and restarts the chat service. No person's data is involved. Nothing else is touched.
# ===========================================================================
param([int]$Seconds = 120, [string]$HostName = 'chat.intellibi.internal')
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
$Proj = Split-Path $Root -Parent
$Py   = Join-Path $Root '.venv\Scripts\python.exe'
$Tool = Join-Path $Proj 'tools\switch_on_chat.py'
$Task = 'IntelliBI Chat Server'
function Restart-Chat {
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { "$($_.CommandLine)" -like '*chat_app*run.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 25                                   # the watchdog starts it again within ~15 s
}
$code = 1
try {
    Write-Host '[1] Echo socket on, chat service restarted ...' -ForegroundColor Cyan
    & $Py $Tool --chat-app $Root --probe on --apply; Restart-Chat
    Write-Host "[2] Holding wss://$HostName/ws/probe open for $Seconds s ..." -ForegroundColor Cyan
    & $Py (Join-Path $Proj 'tools\probe_websocket.py') "wss://$HostName/ws/probe" --seconds $Seconds --every 25
    $code = $LASTEXITCODE
} finally {
    Write-Host '[3] Echo socket off again, chat service restarted ...' -ForegroundColor Cyan
    & $Py $Tool --chat-app $Root --probe off --apply; Restart-Chat
}
Write-Host ''
if ($code -eq 0) { Write-Host 'PASS - a WebSocket stays open through the office network path. Chat can be switched on.' -ForegroundColor Green }
else { Write-Host 'FAIL - see the lines above and send this window to Claude. Nothing was switched on.' -ForegroundColor Red }
exit $code
