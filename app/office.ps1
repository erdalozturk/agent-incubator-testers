# Requires Windows PowerShell 5.1+ and Windows' built-in tar and curl for a fresh download.
[CmdletBinding()]
param(
    [Parameter(Position=0)][ValidateSet('install','setup','open','start','status','stop','restore')][string]$Action = 'open',
    [ValidateSet('auto','both','codex','claude')][string]$Client = 'auto',
    [ValidateRange(0,65535)][int]$Port = 8769
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Test-IncubatorPython([string]$Exe) {
    if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) { return $false }
    try {
        & $Exe -I -B -c 'import sqlite3, ssl, sys; sys.exit(sys.version_info < (3,11))' 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Find-IncubatorPython {
    foreach ($name in 'python.exe','python3.exe') {
        foreach ($cmd in (Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue)) {
            if ($cmd.Source -match '\\Microsoft\\WindowsApps\\') { continue }
            if (Test-IncubatorPython $cmd.Source) { return $cmd.Source }
        }
    }
    $py = Get-Command 'py.exe' -CommandType Application -ErrorAction SilentlyContinue
    if ($py -and $py.Source -notmatch '\\Microsoft\\WindowsApps\\') {
        try {
            $exe = & $py.Source -3 -I -B -c 'import sys; print(sys.executable)' 2>$null
            if ($LASTEXITCODE -eq 0 -and (Test-IncubatorPython $exe)) { return $exe }
        } catch { }
    }

    $tools = $env:INCUBATOR_TOOLS_DIR
    if (-not $tools) { $tools = Join-Path $env:LOCALAPPDATA 'AgentIncubatorTools' }
    if ($tools -notmatch '^[A-Za-z]:[\\/]') { throw 'Use an absolute local drive path for INCUBATOR_TOOLS_DIR.' }
    $arch = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    $platform = switch ($arch) {
        'AMD64' { 'win-x64' }
        'ARM64' { 'win-arm64' }
        default { throw 'Install Python 3.11+ manually on this architecture.' }
    }
    $row = @(Get-Content -LiteralPath (Join-Path $PSScriptRoot 'runtimes.lock') | Where-Object { $_.StartsWith("python $platform ") })
    if ($row.Count -ne 1) { throw 'Missing Python release. Reinstall Incubator.' }
    $kind, $target, $digest, $url = $row[0].Split(' ')
    if ($digest -notmatch '^[a-f0-9]{64}$' -or -not $url.StartsWith('https://github.com/astral-sh/python-build-standalone/releases/download/')) {
        throw 'Invalid Python release. Reinstall Incubator.'
    }
    $dest = Join-Path $tools ("python-" + $digest.Substring(0,16))
    $exe = Join-Path $dest 'python/python.exe'
    if (Test-IncubatorPython $exe) { return $exe }
    if ($Action -in 'status','stop') { throw 'Python unavailable. Run office.ps1 setup first.' }
    if (Test-Path -LiteralPath $dest) { throw "Incomplete runtime in $dest. Move it aside and retry setup." }

    $null = New-Item -ItemType Directory -Path $tools -Force
    $base = (Resolve-Path -LiteralPath $tools).Path
    $work = Join-Path $base ('.setup-' + [guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory -Path $work
    try {
        [Console]::Error.WriteLine('Installing private Python for Incubator...')
        $archive = Join-Path $work 'python.tar.gz'
        $unpack = Join-Path $work 'unpacked'
        $null = New-Item -ItemType Directory -Path $unpack
        & "$env:SystemRoot\System32\curl.exe" --proto '=https' --proto-redir '=https' --fail --silent --show-error --location --connect-timeout 20 --max-time 360 --retry 2 --output $archive $url
        if ($LASTEXITCODE -ne 0) { throw 'Python download failed. Check GitHub access and retry setup.' }
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash -ne $digest) { throw 'Python checksum mismatch. Download discarded.' }
        & "$env:SystemRoot\System32\tar.exe" -xf $archive -C $unpack
        if ($LASTEXITCODE -ne 0 -or -not (Test-IncubatorPython (Join-Path $unpack 'python/python.exe'))) {
            throw 'The downloaded Python failed its startup check.'
        }
        # Publish the whole verified directory once. Another client may have won the race.
        try { [System.IO.Directory]::Move($unpack, $dest) }
        catch { if (-not (Test-IncubatorPython $exe)) { throw } }
        return $exe
    } finally {
        $resolved = (Resolve-Path -LiteralPath $work).Path
        if ($resolved -eq $work -and (Split-Path -Parent $resolved) -eq $base -and (Split-Path -Leaf $resolved) -match '^\.setup-[0-9a-f]{32}$') {
            Remove-Item -LiteralPath $resolved -Recurse -Force
        }
    }
}

$python = Find-IncubatorPython
& $python -B (Join-Path $PSScriptRoot 'launch.py') $Action.ToLowerInvariant() --client $Client.ToLowerInvariant() --port $Port
exit $LASTEXITCODE
