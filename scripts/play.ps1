# Starts the title with the settings this fork is played with (README.md, "How to run it").
#   scripts\play.ps1 -Exe <path of your own copy's executable>
# -Safe         without the newer, faster ways (the first thing to try when something is wrong)
# -RayTracing   the title's own ray-traced indirect light: lit interiors, about a third slower
# -Build        target\diag (the default, the build all measurements are of) or target\release
# -More         other settings: -More @{VICTORY_PANEL='1'}
# Run it from a normal window, not as administrator: the driver then keeps its shader cache elsewhere.
param(
    [Parameter(Mandatory)][string]$Exe,
    [switch]$Safe,
    [switch]$RayTracing,
    [ValidateSet('diag', 'release')][string]$Build = 'diag',
    [hashtable]$More = @{},
    [switch]$PrintSettings
)
$settings = @{
    # UMBRA stability v1: bounded streaming experiment
    # UMBRA FOXHOUND v10: coordinated descriptor / texture paths from supplied NVIDIA fork.
    VICTORY_SHOW_NEW_LATER = '1'; VICTORY_TABLED_REREAD = '1'
    VICTORY_PRELUDE_UPLOADS = '1'; VICTORY_TEXTURE_POOL = '1'; VICTORY_RIPE_BLOCKS = '0'
    VICTORY_HEAP_SYNC_FIRST = '1'; VICTORY_SYNC_IN_PLACE = '1'; VICTORY_SPANS_QUICK = '1'
    VICTORY_SYNC_FINE = '1'; VICTORY_HEAP_SYNC_AT_SUBMIT = '1'; VICTORY_EARLY_DEPTH = '1'
    VICTORY_POOL_SMALL = '0'; VICTORY_QUEUE_HOST_TEXTURES = '0'; VICTORY_LEVELS_ON_DEMAND = '0'
    VICTORY_CARD_BUFFERS_MIN_KB = '64'; VICTORY_SOFT_VIEWS = 'copies'
    # Do not skip shader-written CPU copy-backs by default, nor omit shaders.
    VICTORY_WC_NO_BACK = '0'; VICTORY_WC_NO_BACK_MIN_KB = '1024'
    VICTORY_FPS_LINE = '0'; VICTORY_PANEL = '0'
    VICTORY_MEMORY_MAP = '0' 
    VICTORY_TEXTURE_STAGE_MS = '16'
    VICTORY_TEXTURE_CATCHUP = '0'
    VICTORY_TEXTURE_NO_WAIT = '1'; VICTORY_RELAY = '2'; VICTORY_WIDE_BACK = '1'; VICTORY_CARD_REHASH_RUNS = '1'
    VICTORY_JOIN_COPIES = '1'; VICTORY_INDIRECT_WINDOW = '1'; VICTORY_RELAY_COPY = '1'; VICTORY_CARD_STEPS = '2'
    VICTORY_INDIRECT_BATCH = '2'; VICTORY_MAP_THREADS = '1'; VICTORY_TITLE_PRIORITIES = '0'; VICTORY_CARD_AWAKE = '1'
    VICTORY_SHOW_AFTER = '1'; VICTORY_AMBIENT = '0.8'; VICTORY_D3D12_DRED = 'light'
}
if ($Safe) {
    $settings.VICTORY_UNDER_WIDE = '0'; $settings.VICTORY_LAND_ECHO = '0'
    $settings.VICTORY_SOFT_VIEWS = '0'; $settings.VICTORY_HEAP_SYNC_AT_SUBMIT = '0'
    $settings.VICTORY_SYNC_IN_PLACE = '0'; $settings.VICTORY_SPANS_QUICK = '0'
    $settings.VICTORY_SYNC_FINE = '0'; $settings.VICTORY_HEAP_SYNC_FIRST = '0'
    $settings.VICTORY_PRELUDE_UPLOADS = '0'; $settings.VICTORY_TEXTURE_POOL = '0'
    $settings.VICTORY_EARLY_DEPTH = '0'; $settings.VICTORY_TABLED_REREAD = '0'
    $settings.VICTORY_SHOW_NEW_LATER = '0'
} else {
    $settings.VICTORY_THIN = '1'; $settings.VICTORY_JOIN_PARTS = '8'; $settings.VICTORY_UPLOAD_AHEAD = '1'
}
if ($RayTracing) { $settings.VICTORY_BVH_BUILDER = '1' }
foreach ($k in $More.Keys) { $settings[$k] = $More[$k] }

# The launcher shares the same fast settings for generation and gameplay.
if ($PrintSettings) {
    $settings | ConvertTo-Json -Compress
    return
}

$victory = Join-Path $PSScriptRoot "..\target\$Build\victory.exe"
if (-not (Test-Path $victory)) { Write-Host "No $victory. Build it first (README.md)."; return }
if (-not (Test-Path $Exe)) { Write-Host "No $Exe."; return }
# (Other settings left over in this window go; where your files are stays.)
$paths = 'VICTORY_CONFIG', 'VICTORY_GAME_DIR', 'VICTORY_CACHE_DIR', 'VICTORY_DATA_DIR'
Get-ChildItem Env:VICTORY_* | Where-Object { $_.Name -notin $paths } | ForEach-Object { Remove-Item "Env:$($_.Name)" }
foreach ($k in $settings.Keys) { Set-Item "Env:$k" $settings[$k] }
$Exe = (Resolve-Path $Exe).Path
Push-Location (Join-Path $PSScriptRoot '..')   # victory.toml is looked for here
try { & $victory run $Exe --execute } finally { Pop-Location }
