param([ValidateSet('M0','M1','M2','M3','M4')]$Stage='M0', [ValidateSet('mock','live')]$ModelMode='mock', [switch]$IncludeHoldout)
. "$PSScriptRoot/common.ps1"
if ($IncludeHoldout -and ($Stage -ne 'M4' -or $ModelMode -ne 'live')) { throw "Holdout requires M4 live" }
& $python scripts/verify.py $Stage $ModelMode $IncludeHoldout.IsPresent
exit $LASTEXITCODE
