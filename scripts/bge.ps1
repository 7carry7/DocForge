$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/common.ps1"
function Install-ModelFile($Repo,$Revision,$File,$Folder,$Digest) {
    $directory = Join-Path .tools $Folder
    New-Item -ItemType Directory -Force $directory | Out-Null
    $target = Join-Path $directory (Split-Path $File -Leaf)
    if ((Test-Path $target) -and (Get-FileHash $target).Hash -eq $Digest) { return }
    $temp = "$target.part"
    curl -fLsS --retry 3 --max-time 600 -o $temp "https://huggingface.co/$Repo/resolve/$Revision/$File"
    if ($LASTEXITCODE -or (Get-FileHash $temp).Hash -ne $Digest) { throw "Download or SHA256 failed for $File" }
    Move-Item -LiteralPath $temp -Destination $target -Force
}
$encoder = 'Xenova/bge-m3'
$version = '4de13258303883538bd53b696b452bf8099f0858'
Install-ModelFile $encoder $version 'onnx/model_quantized.onnx' bge '0826F8C1AB9EDF1801DB86C61919D4D108E8BFC0B809EC823AD366882FF0B77D'
Install-ModelFile $encoder $version 'tokenizer.json' bge '6710678B12670BC442B99EDC952C4D996AE309A7020C1FA0096DD245C2FAF790'
$ranker = 'arnauld-a/bge-reranker-v2-m3-onnx-quant-v2'
$revision = '9c4b71a8fe0cd5e8b88df21767b81ff815949b1e'
Install-ModelFile $ranker $revision 'model_quant.onnx' rerank 'F9262F907E8851DC22D2A592314620BFFDC650143F05654B1F53AA0C731356A8'
Install-ModelFile $ranker $revision 'tokenizer.json' rerank '8BF8AFBFD11306BD872018C53BFDF2E160A56F8EDBCF49933324404791C148D3'
