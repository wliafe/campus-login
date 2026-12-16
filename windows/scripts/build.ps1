$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$DistDir = Join-Path $ProjectRoot "dist"

Push-Location -LiteralPath $ProjectRoot
try {
    uv sync --group dev
    if ($LASTEXITCODE -ne 0) { throw "uv sync failed with exit code $LASTEXITCODE" }

    if (Test-Path -LiteralPath $DistDir) {
        $Dist = Get-Item -LiteralPath $DistDir -Force
        if ($Dist.FullName -ne $DistDir -or !$Dist.PSIsContainer -or ($Dist.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Unsafe build output directory: $DistDir"
        }
        Remove-Item -LiteralPath $Dist.FullName -Recurse -Force
    }

    uv run pyinstaller --clean --noconfirm scripts\CampusLogin.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
    Write-Host "Single-file build: $DistDir\CampusLogin.exe"
}
finally {
    Pop-Location
}
