$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/paths.ps1"

Require-File $CMake
Require-File $Ninja
Require-File (Join-Path $PicoSdk 'external/pico_sdk_import.cmake')
Require-File (Join-Path $ArmToolchain 'bin/arm-none-eabi-gcc.exe')
Require-File (Join-Path $Picotool 'picotoolConfig.cmake')
Require-File $ProjectPython

$Target = Join-Path $ProjectRoot 'build/pico2'
Invoke-Checked $CMake @(
    '-S', (Join-Path $ProjectRoot 'firmware'), '-B', $Target, '-G', 'Ninja',
    "-DCMAKE_MAKE_PROGRAM=$Ninja", '-DCMAKE_BUILD_TYPE=Release',
    "-DPICO_SDK_PATH=$PicoSdk", "-DPICO_TOOLCHAIN_PATH=$ArmToolchain",
    "-DPython3_EXECUTABLE=$ProjectPython", "-Dpicotool_DIR=$Picotool",
    '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON'
)
# The SDK builds pioasm as a host tool during the cross build.
Require-File $NativeCxx
$PreviousPath = $env:Path
try {
    $env:Path = "$(Split-Path -Parent $NativeCxx);$PreviousPath"
    Invoke-Checked $CMake @('--build', $Target, '--parallel')
} finally {
    $env:Path = $PreviousPath
}

$Artifacts = Join-Path $ProjectRoot 'artifacts'
New-Item -ItemType Directory -Path $Artifacts -Force | Out-Null
foreach ($Name in 'uf2', 'elf', 'map') {
    $BuildName = if ($Name -eq 'map') { 'Motor_Sound.elf.map' } else { "Motor_Sound.$Name" }
    $Built = Join-Path $Target $BuildName
    if (-not (Test-Path -LiteralPath $Built -PathType Leaf)) {
        throw "Build did not produce $BuildName."
    }
    Copy-Item -LiteralPath $Built -Destination (Join-Path $Artifacts "Motor_Sound.$Name") -Force
}
Get-ChildItem -LiteralPath $Artifacts -File -Filter 'Motor_Sound.*' |
    Select-Object Name, Length
