$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$ToolsRoot = Join-Path $ProjectRoot '.tools'
$PicoRoot = Join-Path $ToolsRoot 'pico'
$PicoSdk = Join-Path $PicoRoot 'sdk/2.3.1'
$ArmToolchain = Join-Path $PicoRoot 'toolchain/15_2_Rel1'
$CMake = Join-Path $PicoRoot 'cmake/v4.3.4/bin/cmake.exe'
$CTest = Join-Path $PicoRoot 'cmake/v4.3.4/bin/ctest.exe'
$Ninja = Join-Path $PicoRoot 'ninja/v1.13.2/ninja.exe'
$Picotool = Join-Path $PicoRoot 'picotool/2.3.1/picotool'
$NativeBundle = 'llvm-mingw-20261202-ucrt-x86_64'
$NativeCxx = Join-Path $ToolsRoot "$NativeBundle/bin/x86_64-w64-mingw32-clang++.exe"
$ProjectPython = Join-Path $ProjectRoot '.venv/Scripts/python.exe'

function Require-File([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Missing $Path. Run scripts/setup.ps1 first."
    }
}

function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program exited with code $LASTEXITCODE."
    }
}
