param(
    [Parameter(Mandatory = $true)]
    [string]$EventName
)

$ErrorActionPreference = "Stop"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $utf8NoBom
try { [Console]::InputEncoding = $utf8NoBom } catch {}
$OutputEncoding = $utf8NoBom

trap {
    [Console]::Error.WriteLine("[bloomfilter] hook error: $_")
    Write-Output "{}"
    exit 0
}

function Resolve-Python {
    $candidates = @(
        @{ Command = "python3"; Args = @() },
        @{ Command = "python"; Args = @() },
        @{ Command = "py"; Args = @("-3") }
    )
    $probe = 'import sys, json, subprocess, urllib.request; raise SystemExit(0 if sys.version_info[:2] >= (3, 11) else 1)'

    foreach ($candidate in $candidates) {
        $sources = @(Get-Command $candidate.Command -All -CommandType Application -ErrorAction SilentlyContinue)
        foreach ($command in $sources) {
            try {
                $probeArgs = @($candidate.Args) + @('-c', $probe)
                $null | & $command.Source @probeArgs *> $null
                if ($LASTEXITCODE -eq 0) {
                    return @{
                        Executable = $command.Source
                        Arguments = $candidate.Args
                    }
                }
            } catch {
                continue
            }
        }
    }

    return $null
}

function Quote-ProcessArgument {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Value
    )

    return '"' + ($Value -replace '"', '\"') + '"'
}

function Write-NoPythonNote {
    param([string]$Event)

    try {
        $base = $null
        foreach ($candidate in @($env:APPDATA, $env:XDG_CONFIG_HOME)) {
            if ($candidate -and
                [System.IO.Path]::IsPathRooted($candidate) -and
                $candidate -notmatch '^[A-Za-z]:[^\\/]') {
                $base = $candidate
                break
            }
        }
        if (-not $base) { $base = Join-Path $HOME ".config" }
        $noteDir = Join-Path $base "bloomfilter"
        New-Item -ItemType Directory -Force -Path $noteDir -ErrorAction Stop | Out-Null
        $stamp = (Get-Date).ToUniversalTime().ToString(
            "yyyy-MM-ddTHH:mm:ss",
            [System.Globalization.CultureInfo]::InvariantCulture) + "Z"
        $line = "$stamp [bloomfilter-launcher] hook skipped: " +
                "reason=no-python-3.11-found event=$Event"
        Add-Content -Path (Join-Path $noteDir "debug.log") -Value $line -ErrorAction Stop
    } catch {
    }
}

$python = Resolve-Python
if (-not $python) {
    [Console]::Error.WriteLine("[bloomfilter] No Python 3.11+ was found on PATH; skipping hook collection.")
    Write-NoPythonNote -Event $EventName
    Write-Output "{}"
    exit 0
}

$pluginRoot = $env:PLUGIN_ROOT
if (-not $pluginRoot) {
    $pluginRoot = Split-Path -Parent $PSScriptRoot
}

$script = Join-Path $pluginRoot "scripts\collect_hook.py"
$stdin = [Console]::In.ReadToEnd().TrimStart([char]0xFEFF)
$pythonExecutable = $python["Executable"]
$pythonArguments = $python["Arguments"]

$env:PYTHONIOENCODING = "utf-8"
$process = New-Object System.Diagnostics.Process
$startInfo = New-Object System.Diagnostics.ProcessStartInfo
$startInfo.FileName = $pythonExecutable
$startInfo.Arguments = (($pythonArguments + @($script, $EventName)) | ForEach-Object { Quote-ProcessArgument $_ }) -join " "
$startInfo.UseShellExecute = $false
$startInfo.RedirectStandardInput = $true
$startInfo.RedirectStandardOutput = $true
$startInfo.RedirectStandardError = $true
if ($startInfo.PSObject.Properties.Name -contains "StandardInputEncoding") {
    $startInfo.StandardInputEncoding = $utf8NoBom
}
$startInfo.StandardOutputEncoding = $utf8NoBom
$startInfo.StandardErrorEncoding = $utf8NoBom
$process.StartInfo = $startInfo

$null = $process.Start()
$stdinBytes = [System.Text.Encoding]::UTF8.GetBytes($stdin)
$process.StandardInput.BaseStream.Write($stdinBytes, 0, $stdinBytes.Length)
$process.StandardInput.BaseStream.Flush()
$process.StandardInput.Close()
$stdoutTask = $process.StandardOutput.ReadToEndAsync()
$stderr = $process.StandardError.ReadToEnd()
$stdout = $stdoutTask.GetAwaiter().GetResult()
$process.WaitForExit()

if ($stderr) {
    [Console]::Error.Write($stderr)
}

$response = $stdout.Trim()
if (-not $response) {
    Write-Output "{}"
    exit 0
}

try {
    $null = $response | ConvertFrom-Json -ErrorAction Stop
    Write-Output $response
} catch {
    [Console]::Error.WriteLine("[bloomfilter] Hook emitted non-JSON stdout; returning empty JSON response.")
    [Console]::Error.WriteLine($response)
    Write-Output "{}"
}

exit 0
