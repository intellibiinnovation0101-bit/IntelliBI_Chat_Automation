# ===========================================================================
#  IntelliBI Chat - MAKE THE CERTIFICATE (Dell). Run via "Make Chat Certificate (Dell).bat".
#  Uses the EXISTING private "IntelliBI Internal Root CA" (never makes a second one) to sign a certificate for
#  chat.intellibi.internal and 192.168.1.207 (change with -Ip). Writes chat_app\certs\chat.crt, chat.key, intellibi_root_ca.crt
#  and a zip  private_packages\Chat_Certificate_Package.zip  to carry to the Office PC the way Identity's certificate package is
#  (private Drive / USB, NEVER GitHub: chat.key is private). Both folders are ignored by git.
# ===========================================================================
param([string]$CaDir = '', [string]$Ip = '192.168.1.207')
$ErrorActionPreference = 'Stop'
$Proj = $PSScriptRoot
$Parent = Split-Path $Proj -Parent
$Py = ''
foreach ($c in @((Join-Path $Proj 'chat_app\.venv\Scripts\python.exe'), (Join-Path $Parent 'IntelliBI_Identity_Automation\deploy\.venv\Scripts\python.exe'))) { if (Test-Path $c) { $Py = $c; break } }
if (-not $Py) { $g = Get-Command py -ErrorAction SilentlyContinue; if ($g) { $Py = 'py' } else { $Py = 'python' } }
if (-not $CaDir) {
    $found = @(Get-ChildItem -Path $Parent -Recurse -Depth 6 -Filter 'intellibi_root_ca.key' -ErrorAction SilentlyContinue | Where-Object { $_.FullName -notmatch '_to_delete' } | ForEach-Object { $_.DirectoryName } | Select-Object -Unique)
    if ($found.Count -eq 1) { $CaDir = $found[0]; Write-Host "Root CA folder found: $CaDir" }
    else {
        if ($found.Count -gt 1) { Write-Host 'Several folders hold intellibi_root_ca.key:'; $found | ForEach-Object { Write-Host "   $_" } }
        $CaDir = (Read-Host 'Folder that holds intellibi_root_ca.crt and intellibi_root_ca.key (the one SalesIntel / OperationsIntel use)').Trim('" ')
    }
}
$out = Join-Path $Proj 'chat_app\certs'
& $Py (Join-Path $Proj 'tools\make_chat_cert.py') --ca-dir $CaDir --ip $Ip --out $out
if ($LASTEXITCODE) { throw 'The certificate was not made (see above).' }
$pk = Join-Path $Proj 'private_packages'
New-Item -ItemType Directory -Force -Path $pk | Out-Null
$zip = Join-Path $pk 'Chat_Certificate_Package.zip'
if (Test-Path $zip) { Move-Item $zip ($zip + '.old') -Force }
Compress-Archive -Path (Join-Path $out 'chat.crt'), (Join-Path $out 'chat.key'), (Join-Path $out 'intellibi_root_ca.crt') -DestinationPath $zip
Write-Host ''
Write-Host "Certificate made. Package for the Office PC: $zip" -ForegroundColor Green
Write-Host 'Carry it like Identity''s certificate package (private Drive / USB) and unzip the 3 files into chat_app\certs on the Office PC. Do NOT put it on GitHub.'
