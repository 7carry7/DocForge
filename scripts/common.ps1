$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
$python = if ($IsWindows) { '.venv/Scripts/python.exe' } else { '.venv/bin/python' }
$env:PYTHONUTF8='1'
