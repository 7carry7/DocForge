# CPU baseline for Windows and Linux x64. Model files stay under .tools.
param([switch]$Install, [switch]$PrepareOnly)
. "$PSScriptRoot/common.ps1"
$hash = '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e'
if ($Install) {
    New-Item -ItemType Directory -Force .tools | Out-Null
    if (-not (Test-Path .tools/qwen.gguf)) {
        $url = 'https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf'
        curl -fLsS --retry 3 --max-time 600 -o .tools/qwen.gguf.part $url
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
        if ((Get-FileHash .tools/qwen.gguf.part).Hash -ne $hash) { throw 'GGUF checksum mismatch' }
        Move-Item -LiteralPath .tools/qwen.gguf.part -Destination .tools/qwen.gguf
    }
    $platform = if ($IsWindows) { 'win-x64' } else { 'linux-x64' }
    npm --prefix .tools install --ignore-scripts --omit=optional --no-audit --no-fund node-llama-cpp@3.14.5 "@node-llama-cpp/${platform}@3.14.5"
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
if (-not (Test-Path .tools/qwen.gguf) -or -not (Test-Path .tools/node_modules/node-llama-cpp)) {
    throw 'Missing model or runtime. Run scripts/qwen.ps1 -Install first.'
}
if ((Get-FileHash .tools/qwen.gguf -Algorithm SHA256).Hash -ne $hash) { throw 'GGUF checksum mismatch' }
if (-not $PrepareOnly) { node scripts/local-model.mjs }
exit $LASTEXITCODE
