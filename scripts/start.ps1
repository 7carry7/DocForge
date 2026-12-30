param([ValidateSet('local')]$Profile='local')
. "$PSScriptRoot/common.ps1"
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if ((Get-Content .env -Raw) -match '(?m)^DF_PASSWORD=\r?$') {
    $password = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
    $content = (Get-Content .env -Raw) -replace '(?m)^DF_PASSWORD=\r?$', "DF_PASSWORD=$password"
    Set-Content .env $content -NoNewline
}
docker compose --env-file .env -f infra/compose.yaml up -d
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& $python tests/infra.py
exit $LASTEXITCODE
