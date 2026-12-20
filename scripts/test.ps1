$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/paths.ps1"

Require-File $CMake
Require-File $Ninja
Require-File $NativeCxx
Require-File $ProjectPython

$Target = Join-Path $ProjectRoot 'build/native'
Invoke-Checked $CMake @(
    '-S', (Join-Path $ProjectRoot 'firmware'), '-B', $Target, '-G', 'Ninja',
    "-DCMAKE_MAKE_PROGRAM=$Ninja", "-DCMAKE_CXX_COMPILER=$NativeCxx",
    '-DCMAKE_BUILD_TYPE=Release', '-DMOTOR_SOUND_NATIVE=ON', "-DPICO_SDK_PATH=$PicoSdk"
)
Invoke-Checked $CMake @('--build', $Target, '--parallel')
$Failures = @()
& $CTest --test-dir $Target --output-on-failure
if ($LASTEXITCODE) { $Failures += 'C++ tests' }
Push-Location $ProjectRoot
try {
    & $ProjectPython -m pytest
    if ($LASTEXITCODE) { $Failures += 'Python tests' }
} finally {
    Pop-Location
}
if ($Failures.Count) { throw "Failed: $($Failures -join ', ')" }
