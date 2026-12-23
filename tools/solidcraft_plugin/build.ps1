# Build the VisualopenEMS Ports SolidCraft plugin.
#
# Requires cargo with the wasm32-unknown-unknown target and wasm-tools on PATH.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $here "visualopenems-ports-src"
$pkg = Join-Path $here "visualopenems-ports"
$zip = Join-Path $here "visualopenems-ports.zip"

cargo build --release --target wasm32-unknown-unknown --manifest-path (Join-Path $src "Cargo.toml")
wasm-tools component new `
    (Join-Path $src "target\wasm32-unknown-unknown\release\visualopenems_ports.wasm") `
    -o (Join-Path $pkg "visualopenems-ports.wasm")
solidcraft-cli plugin check $pkg
solidcraft-cli plugin test $pkg --require-cases
Remove-Item $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $pkg "plugin.json"), (Join-Path $pkg "visualopenems-ports.wasm") -DestinationPath $zip
Write-Host "Wrote $zip"
