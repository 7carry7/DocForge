param([string]$OutputFile)
. "$PSScriptRoot/common.ps1"
$issues = [Collections.Generic.List[string]]::new()
function Read-Version($name, $exe, [string[]]$arguments, $pattern) {
    try {
        $raw = & $exe @arguments 2>&1
        if ($LASTEXITCODE -eq 0 -and ($raw -join ' ') -match $pattern) { return $Matches[1] }
    } catch {}
    $issues.Add($name)
    return $null
}
$versions = [ordered]@{
    jdk = Read-Version 'JDK 21' javac '-version' 'javac (21[.\d]*)'
    maven = Read-Version 'Maven 3.9' mvn '-v' 'Maven (3\.9\.\d+)'
    node = Read-Version 'Node' node '-v' 'v((?:2[2-9]|[3-9]\d)\.\d+\.\d+)'
    npm = Read-Version 'npm' npm '-v' '(\d+\.\d+\.\d+)'
    python = Read-Version 'Python 3.12 venv' $python '-V' 'Python (3\.12\.\d+)'
    docker = Read-Version 'Docker engine' docker @('version','--format','{{.Server.Version}}') '(\d+\.\d+\.\d+)'
    compose = Read-Version 'Compose' docker @('compose','version','--short') '(\d+\.\d+\.\d+)'
}
$ports = [ordered]@{}
try {
    $listeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
} catch {
    $listeners = $null
    $issues.Add('TCP listener inspection')
}
foreach ($port in 8080,8000,5173,13306,19000,19200,15672,16379) {
    $ports["$port"] = if ($null -eq $listeners) { 'unknown' } elseif ($listeners.Port -contains $port) { 'occupied' } else { 'free' }
}
$disk = (Get-Item .).PSDrive.Free
$memory = [GC]::GetGCMemoryInfo().TotalAvailableMemoryBytes
if (!$disk -or !$memory) { $issues.Add('resources') }
$result = [ordered]@{
    versions=$versions
    memoryGiB=[math]::Round($memory/1GB,2)
    freeDiskGiB=[math]::Round($disk/1GB,2)
    ports=$ports
    missing=$issues
} | ConvertTo-Json -Depth 5
if ($OutputFile) { Set-Content $OutputFile $result }
$result
if ($issues.Count) { exit 1 }
exit 0
