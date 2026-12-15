$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/paths.ps1"
Require-File $ProjectPython
Push-Location $ProjectRoot
try {
    Invoke-Checked $ProjectPython @('-m', 'pip', 'install', '-r', 'host/requirements.txt',
        '-r', 'scripts/portable-requirements.txt')
    $Stage = Join-Path $ProjectRoot 'build/portable'
    $Output = Join-Path $Stage 'stage'
    $Profiles = Join-Path $ProjectRoot 'host/motor_sound/default_profiles.json'
    $Model = Join-Path $ProjectRoot 'host/motor_sound/basic_pitch.onnx'
    $VersionInfo = Join-Path $ProjectRoot 'scripts/portable-version.txt'
    Invoke-Checked $ProjectPython @('-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed',
        '--name', 'Motor_Sound_Player', '--paths', 'host', '--distpath', $Output,
        '--workpath', (Join-Path $Stage 'work'), '--specpath', $Stage,
        '--version-file', $VersionInfo,
        '--add-data', "${Profiles}:motor_sound", '--add-data', "${Model}:motor_sound", 'scripts/portable_entry.py')
    Invoke-Checked $ProjectPython @('scripts/package_portable.py',
        (Join-Path $Output 'Motor_Sound_Player'), (Join-Path $ProjectRoot 'dist'))
} finally {
    Pop-Location
}
