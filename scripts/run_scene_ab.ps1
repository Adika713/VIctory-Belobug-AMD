$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $project
try {
    cargo build --locked --profile diag -p victory --features diagnostics
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    py -3 "$PSScriptRoot\scene_ab.py" --project $project
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
