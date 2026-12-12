$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/paths.ps1"
Require-File $ProjectPython
$OriginalPythonPath = $env:PYTHONPATH
Push-Location $ProjectRoot
try {
    $env:PYTHONPATH = Join-Path $ProjectRoot 'host'
    & $ProjectPython -m motor_sound.gui @args
    $Code = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $OriginalPythonPath
    Pop-Location
}
exit $Code
