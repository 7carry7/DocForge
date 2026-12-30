# Optional CPU baseline, Windows x64. Model files stay under the ignored .tools directory.
param([switch]$Install)
. "$PSScriptRoot/common.ps1"
$hash = '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e'
if ($Install) {
    New-Item -ItemType Directory -Force .tools | Out-Null
    if (-not (Test-Path .tools/qwen.gguf)) {
        $url = 'https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf'
        curl.exe -fLsS --retry 2 -o .tools/qwen.gguf $url
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
    }
    npm --prefix .tools install --ignore-scripts --no-audit --no-fund node-llama-cpp@3.14.5 @node-llama-cpp/win-x64@3.14.5
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
if (-not (Test-Path .tools/qwen.gguf) -or -not (Test-Path .tools/node_modules/node-llama-cpp)) {
    throw 'Missing model or runtime. Run scripts/qwen.ps1 -Install first.'
}
if ((Get-FileHash .tools/qwen.gguf -Algorithm SHA256).Hash -ne $hash) { throw 'GGUF checksum mismatch' }
node scripts/local-model.mjs
exit $LASTEXITCODE
