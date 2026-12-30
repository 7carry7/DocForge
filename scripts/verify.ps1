param([ValidateSet('M0','M1','M2')]$Stage='M0', [ValidateSet('mock','live')]$ModelMode='mock')
. "$PSScriptRoot/common.ps1"
& $python scripts/verify.py $Stage $ModelMode
exit $LASTEXITCODE
