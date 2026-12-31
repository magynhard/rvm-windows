param(
    [string]$OutputDir = "",
    [string]$CopyTo = "",
    [string]$Scenes = "",
    [switch]$Rebuild
)

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$RvmExe = Join-Path $RepoRoot "bin\rvm.exe"
$Generator = Join-Path $PSScriptRoot "generate-screenshots.py"

if (-not $OutputDir) {
    $OutputDir = Join-Path $RepoRoot "tmp\screenshots"
}

if ($Rebuild -or -not (Test-Path -LiteralPath $RvmExe)) {
    Write-Host "Building bin\rvm.exe..."
    Push-Location $RepoRoot
    try {
        crystal run scripts/build.cr
        if ($LASTEXITCODE -ne 0) {
            throw "Build failed with exit code $LASTEXITCODE"
        }
    }
    finally {
        Pop-Location
    }
}

$pyArgs = @($Generator, "--output", $OutputDir, "--executable", $RvmExe)
if ($Scenes) {
    $pyArgs += @("--scenes", $Scenes)
}

python @pyArgs
if ($LASTEXITCODE -ne 0) {
    throw "Screenshot generation failed with exit code $LASTEXITCODE"
}

if ($CopyTo) {
    New-Item -ItemType Directory -Path $CopyTo -Force | Out-Null
    Copy-Item -Path (Join-Path $OutputDir "*.png") -Destination $CopyTo -Force
    Write-Host "Copied screenshots to $CopyTo"
}
