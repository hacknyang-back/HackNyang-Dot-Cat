# Windows PowerShell 5.1. Only launch a native executable, never pass prompts to cmd.exe.
$ErrorActionPreference = 'Stop'
if ($args.Count -lt 1 -or $args[0] -notin @('codex','claude')) {
    throw 'nyang codex|claude [--name NAME] [-- CLI_ARGS...]'
}
$engine = $args[0].ToLowerInvariant()
$name = ''
$index = 1
if ($args[$index] -eq '--name') {
    if ($args.Count -lt 3) { throw '--name NAME' }
    $name = [string]$args[2]
    $index = 3
}
if ($args[$index] -eq '--') { $index++ }
$pass = @()
for (; $index -lt $args.Count; $index++) { $pass += [string]$args[$index] }
$exe = Get-Command "$engine.exe" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source
if (-not $exe -and $engine -eq 'codex') {
    $shim = Get-Command codex.cmd -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($shim) {
        $parent = Join-Path (Split-Path $shim.Source) 'node_modules\@openai'
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {'arm64'} else {'x64'}
        $cpu = if ($arch -eq 'arm64') {'aarch64'} else {'x86_64'}
        foreach ($pkg in @("codex\node_modules\@openai\codex-win32-$arch","codex-win32-$arch",'codex')) {
            foreach ($dir in @('bin','codex')) {
                $candidate = Join-Path $parent "$pkg\vendor\$cpu-pc-windows-msvc\$dir\codex.exe"
                if (Test-Path -LiteralPath $candidate -PathType Leaf) { $exe = $candidate; break }
            }
            if ($exe) { break }
        }
    }
}
if (-not $exe) { throw "Could not find $engine.exe. Run the original CLI directly." }
$uid = ''
if ($pass.Count -ge 2 -and (($engine -eq 'codex' -and $pass[0] -ceq 'resume') -or
        ($engine -eq 'claude' -and $pass[0] -ceq '--resume')) -and
        $pass[1] -match '^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$') {
    $uid = $pass[1].ToLowerInvariant()
}
try {
    $dir = Join-Path $env:USERPROFILE '.local\share\dot-cat\launch'
    [void][IO.Directory]::CreateDirectory($dir)
    $path = Join-Path $dir ([guid]::NewGuid().ToString('N'))
    $data = @{engine=$engine; name=$name.Substring(0,[math]::Min(64,$name.Length)); uid=$uid; at=[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()}
    [IO.File]::WriteAllText("$path.tmp",($data | ConvertTo-Json -Compress),[Text.UTF8Encoding]::new($false))
    [IO.File]::Move("$path.tmp","$path.json")
    foreach ($old in [IO.Directory]::EnumerateFiles($dir,'*.json')) {
        if ([IO.Path]::GetFileName($old) -match '^[a-f0-9]{32}\.json$' -and
             [IO.File]::GetLastWriteTimeUtc($old) -lt [datetime]::UtcNow.AddDays(-1)) {
            [IO.File]::Delete($old)
        }
    }
} catch { }
$start = [Diagnostics.ProcessStartInfo]::new()
$start.FileName = $exe
$start.UseShellExecute = $false
$start.WorkingDirectory = (Get-Location).ProviderPath
$quoted = foreach ($word in $pass) {
    '"' + (($word -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
}
$start.Arguments = $quoted -join ' '
$child = [Diagnostics.Process]::Start($start)
try {
    while (-not $child.WaitForExit(100)) { }
    exit $child.ExitCode
} finally { $child.Dispose() }
