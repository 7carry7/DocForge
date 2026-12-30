param([Parameter(Mandatory)][ValidateSet('build','verify')]$Action)
. "$PSScriptRoot/common.ps1"
& $python -m fixtures.generators $Action
exit $LASTEXITCODE
