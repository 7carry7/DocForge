param([ValidateSet('mock','live')]$ModelMode='mock', [ValidateRange(0,10000)][int]$ModelCalls=0)
. "$PSScriptRoot/common.ps1"
pwsh -NoProfile -File scripts/start.ps1 -Profile local
if ($LASTEXITCODE) { exit $LASTEXITCODE }
mvn -B -q -f backend/pom.xml package
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& $python -m scripts.services $ModelMode $ModelCalls
exit $LASTEXITCODE
