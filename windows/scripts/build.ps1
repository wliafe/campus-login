$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot

Push-Location $ProjectRoot
try {
    uv sync --group dev
    uv run pyinstaller --clean --noconfirm scripts\CampusLogin.spec
    Compress-Archive -Path "$ProjectRoot\dist\CampusLogin-portable\*" `
        -DestinationPath "$ProjectRoot\dist\CampusLogin-portable.zip" -Force
    Write-Host "Single-file build: $ProjectRoot\dist\CampusLogin.exe"
    Write-Host "Portable fallback: $ProjectRoot\dist\CampusLogin-portable.zip"
}
finally {
    Pop-Location
}
