$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/paths.ps1"

New-Item -ItemType Directory -Path $ToolsRoot -Force | Out-Null
if (-not (Test-Path -LiteralPath $ProjectPython -PathType Leaf)) {
    Invoke-Checked 'python' @('-m', 'venv', (Join-Path $ProjectRoot '.venv'))
}
Invoke-Checked $ProjectPython @('-m', 'pip', 'install', '-r',
    (Join-Path $ProjectRoot 'host/requirements.txt'))

if (-not (Test-Path -LiteralPath (Join-Path $PicoSdk 'lib/tinyusb/src/tusb.h')) -or
    -not (Test-Path -LiteralPath (Join-Path $ArmToolchain 'bin/arm-none-eabi-gcc.exe')) -or
    -not (Test-Path -LiteralPath $CMake) -or -not (Test-Path -LiteralPath $Ninja) -or
    -not (Test-Path -LiteralPath (Join-Path $Picotool 'picotool.exe'))) {
    $Installer = Join-Path $ToolsRoot 'install_pico_tools.py'
    $InstallerCommit = '1a3302b97f8ffef0992d28f6db968727ae625e7e'
    $DataCommit = 'd98dd7a3deb4a7d64e5a8cbdc854766fd947893e'
    $DataUrl = "https://raw.githubusercontent.com/raspberrypi/pico-vscode/$DataCommit/data/0.22.0"
    Invoke-WebRequest -UseBasicParsing -OutFile $Installer -Uri (
        "https://raw.githubusercontent.com/raspberrypi/pico-sdk-tools/$InstallerCommit/installer/install_pico_tools.py"
    )
    Invoke-Checked $ProjectPython @($Installer, '2.3.1', '--install-dir', $PicoRoot,
        '--only', 'sdk,arm-toolchain,cmake,ninja,picotool', '--no-picorc',
        '--extension-data-url', $DataUrl, '--picotool-tag', 'v2.3.1-0')
}

if (-not (Test-Path -LiteralPath $NativeCxx -PathType Leaf)) {
    $Archive = Join-Path $ToolsRoot "$NativeBundle.zip"
    if (-not (Test-Path -LiteralPath $Archive)) {
        Invoke-Checked 'curl.exe' @('--fail', '--location', '--silent', '--show-error',
            '--output', "$Archive.part",
            "https://github.com/mstorsjo/llvm-mingw/releases/download/20261202/$NativeBundle.zip")
        Move-Item -LiteralPath "$Archive.part" -Destination $Archive
    }
    Invoke-Checked 'tar.exe' @('-xf', $Archive, '-C', $ToolsRoot)
}
Require-File $CMake
Require-File $Ninja
Require-File $NativeCxx
