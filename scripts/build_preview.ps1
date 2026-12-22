param(
  [switch]$SidecarOnly,
  [switch]$Cuda,
  [switch]$ForcePython,
  [switch]$NoUpdater
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

$StageArgs = @("scripts/prepare_sidecar_bundle.py")
if ($SidecarOnly) { $StageArgs += "--sidecar-only" }
if ($Cuda) { $StageArgs += "--cuda" }
if ($ForcePython) { $StageArgs += "--force-python" }

$KeyPath = Join-Path $env:USERPROFILE ".tauri\satz.key"
if ((-not $NoUpdater) -and (Test-Path $KeyPath) -and -not $env:TAURI_SIGNING_PRIVATE_KEY) {
  $env:TAURI_SIGNING_PRIVATE_KEY = (Get-Content -Raw $KeyPath).Trim()
}

if ((-not $NoUpdater) -and $env:TAURI_SIGNING_PRIVATE_KEY) {
  if ([string]::IsNullOrEmpty($env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD) -and $env:SATZ_ALLOW_UNPROTECTED_KEY -ne "1") {
    throw "Refusing to sign updater artifacts with empty TAURI_SIGNING_PRIVATE_KEY_PASSWORD. Set TAURI_SIGNING_PRIVATE_KEY_PASSWORD (or SATZ_ALLOW_UNPROTECTED_KEY=1 for explicit opt-out)."
  }
}

Write-Host "[satz-build] Staging sidecar & relocatable Python runtime..."
$PyExe = if (Test-Path "..\sgs\.venv\Scripts\python.exe") { "..\sgs\.venv\Scripts\python.exe" } else { "python" }
& $PyExe @StageArgs
if ($LASTEXITCODE -ne 0) { throw "prepare_sidecar_bundle.py failed ($LASTEXITCODE)" }

$TauriArgs = @("build", "--config", "src-tauri/tauri.bundle.conf.json")
if ($NoUpdater -or -not $env:TAURI_SIGNING_PRIVATE_KEY) {
  if (-not $NoUpdater) {
    Write-Host "[satz-build] No %USERPROFILE%\.tauri\satz.key or TAURI_SIGNING_PRIVATE_KEY found; disabling updater artifact signing (-NoUpdater)."
  }
  $TauriArgs += @("--config", "src-tauri/tauri.bundle.noupdater.conf.json")
}

Write-Host "[satz-build] Running Tauri release bundle..."
$LocalTauri = Join-Path $RepoRoot "node_modules\.bin\tauri.cmd"
if (Test-Path $LocalTauri) {
  & $LocalTauri @TauriArgs
} else {
  & npm run tauri -- @TauriArgs
}
if ($LASTEXITCODE -ne 0) { throw "tauri build failed ($LASTEXITCODE)" }
Write-Host "[satz-build] Done. Installers are under src-tauri/target/release/bundle/"
