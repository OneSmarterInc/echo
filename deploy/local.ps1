param([ValidateSet('start','stop','status','logs')][string]$Action = 'start')
$ErrorActionPreference = 'Stop'
$echoRoot = Split-Path $PSScriptRoot -Parent
$composeArgs = @('compose','-p','echo','-f','compose.yaml','-f','compose.local.yaml')
switch ($Action) {
    'start' { $composeArgs += @('up','-d') }
    'stop' { $composeArgs += @('stop') }
    'status' { $composeArgs += @('ps') }
    'logs' { $composeArgs += @('logs','--tail','100') }
}
& wsl -d Ubuntu-24.04 -u root --cd $echoRoot -- docker @composeArgs
if ($LASTEXITCODE -ne 0) { throw "Echo command failed with exit code $LASTEXITCODE" }
if ($Action -eq 'start') { Write-Host 'Echo: http://localhost:8088' }
