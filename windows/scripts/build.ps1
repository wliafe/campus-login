$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot

Push-Location $ProjectRoot
try {
    uv sync --group dev
    uv run pyinstaller --clean --noconfirm scripts\CampusLink.spec
    Compress-Archive -Path "$ProjectRoot\dist\CampusLink-portable\*" `
        -DestinationPath "$ProjectRoot\dist\CampusLink-portable.zip" -Force
    Write-Host "Single-file build: $ProjectRoot\dist\CampusLink.exe"
    Write-Host "Portable fallback: $ProjectRoot\dist\CampusLink-portable.zip"
}
finally {
    Pop-Location
}
