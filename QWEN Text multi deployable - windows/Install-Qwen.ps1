#Requires -Version 5.1
<#
.SYNOPSIS
    One-shot Qwen setup for Windows: hardware check, Ollama install, model download, smoke test.

.DESCRIPTION
    1. Checks Windows build, CPU, RAM, GPU (vendor, VRAM, driver) and free disk space.
    2. Works out which Qwen models fit this machine and recommends one.
    3. Installs or updates Ollama (official installer, signature verified, no admin needed).
    4. Pulls the chosen model(s).
    5. Runs a short test prompt and reports speed and whether the GPU was actually used.

    Safe to re-run: it skips anything already installed or downloaded.
    Everything shown on screen is also written to Install-Qwen.log next to this script.
    The window stays open at the end, on success or failure, until you press Enter.

    Easiest way to start it: double-click Install-Qwen.cmd (kept in the same folder).

.PARAMETER Model
    One or more Ollama tags to install, skipping the menu. Example: -Model qwen3.5:9b,qwen2.5-coder:7b

.PARAMETER ModelsDir
    Folder to store models in (sets the OLLAMA_MODELS user variable). Use this if C: is short on space.

.PARAMETER CheckOnly
    Hardware report and model fit table only. Installs and downloads nothing.

.PARAMETER Yes
    No prompts. Accepts the recommended model unless -Model is given. Does not pause at the end.

.PARAMETER SkipTest
    Skip the test prompt after download.

.PARAMETER Chat
    Drop straight into a chat with the first installed model when finished.

.PARAMETER NoPause
    Do not wait for Enter at the end (the .cmd launcher uses this and pauses itself).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\Install-Qwen.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\Install-Qwen.ps1 -CheckOnly

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\Install-Qwen.ps1 -Yes -ModelsDir D:\AI\ollama-models

.NOTES
    Model catalog checked against ollama.com/library on 2026-11-30.
    Remove a model later with:  ollama rm <tag>
    Uninstall Ollama from Settings > Apps, then delete %USERPROFILE%\.ollama
#>
[CmdletBinding()]
param(
    [string[]]$Model,
    [string]$ModelsDir,
    [switch]$CheckOnly,
    [switch]$Yes,
    [switch]$SkipTest,
    [switch]$Chat,
    [switch]$NoPause
)

$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }

# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
$Api              = 'http://127.0.0.1:11434'
$InstallerUrl     = 'https://ollama.com/download/OllamaSetup.exe'
$MinOllama        = [version]'0.35.0'     # needed for the qwen3.6 / qwen3.8 tags
$MinNvidiaDriver  = [version]'551.61'     # Ollama's stated minimum on Windows
$MinWindowsBuild  = 19045                 # Windows 10 22H2
$StageCount       = 5

# Rank = rough quality order used for the recommendation (higher is better).
# CpuMinRam = RAM (GB) at which the model is still pleasant on CPU only; 0 = never auto-pick on CPU.
$Catalog = @(
    [pscustomobject]@{ Tag = 'qwen3.5:0.8b';       SizeGB = 1.2;  Rank = 1; CpuMinRam = 4;  Note = 'Tiny. Runs on anything.' }
    [pscustomobject]@{ Tag = 'qwen3.5:2b';         SizeGB = 2.7;  Rank = 2; CpuMinRam = 8;  Note = 'Small and quick.' }
    [pscustomobject]@{ Tag = 'qwen3.5:4b';         SizeGB = 3.4;  Rank = 3; CpuMinRam = 12; Note = 'Good on CPU or a 6 GB card.' }
    [pscustomobject]@{ Tag = 'qwen3.5:9b';         SizeGB = 6.6;  Rank = 4; CpuMinRam = 24; Note = 'Sweet spot for 10-16 GB cards.' }
    [pscustomobject]@{ Tag = 'qwen3.6:35b-a3b';    SizeGB = 23;   Rank = 5; CpuMinRam = 0;  Note = 'MoE, fast for its size, copes with a GPU+RAM split.' }
    [pscustomobject]@{ Tag = 'qwen3.8:27b';        SizeGB = 18;   Rank = 6; CpuMinRam = 0;  Note = 'Newest open Qwen. Wants a 24 GB card.' }
    [pscustomobject]@{ Tag = 'qwen2.5-coder:7b';   SizeGB = 4.7;  Rank = 0; CpuMinRam = 0;  Note = 'Coding, small. Older generation.' }
    [pscustomobject]@{ Tag = 'qwen3.6:27b-coding'; SizeGB = 18;   Rank = 0; CpuMinRam = 0;  Note = 'Coding tune. Wants a 24 GB card.' }
)

# Run state, used for the progress bar and the summary at the end.
$script:StageNumber = 0
$script:StageTitle  = 'Starting up'
$script:Report      = New-Object System.Collections.ArrayList
$script:LogPath     = $null

# ----------------------------------------------------------------------------
# Output, status and progress helpers
# ----------------------------------------------------------------------------
function Write-Ok([string]$Text)   { Write-Host "  [ok]   $Text" -ForegroundColor Green }
function Write-Info([string]$Text) { Write-Host "  [..]   $Text" }
function Write-Warn([string]$Text) { Write-Host "  [warn] $Text" -ForegroundColor Yellow }
function Write-Bad([string]$Text)  { Write-Host "  [fail] $Text" -ForegroundColor Red }

function Show-Overall {
    $percent = [int](100 * ([math]::Max($script:StageNumber - 1, 0)) / $StageCount)
    Write-Progress -Id 0 -Activity 'Qwen setup' -Status "Step $($script:StageNumber) of ${StageCount}: $($script:StageTitle)" -PercentComplete $percent
}

function Hide-Progress {
    Write-Progress -Id 1 -Activity 'Working' -Completed
    Write-Progress -Id 0 -Activity 'Qwen setup' -Completed
}

function Start-Stage([int]$Number, [string]$Title) {
    $script:StageNumber = $Number
    $script:StageTitle  = $Title
    Write-Host ''
    Write-Host "== [$Number/$StageCount] $Title" -ForegroundColor Cyan
    Show-Overall
}

function Show-Task([string]$Activity, [string]$Status, [int]$Percent = -1) {
    if ($Percent -ge 0) {
        Write-Progress -Id 1 -ParentId 0 -Activity $Activity -Status $Status -PercentComplete ([math]::Min($Percent, 100))
    } else {
        Write-Progress -Id 1 -ParentId 0 -Activity $Activity -Status $Status
    }
}

function Clear-Task { Write-Progress -Id 1 -ParentId 0 -Activity 'Working' -Completed }

function Add-Report([string]$State, [string]$Detail) {
    $null = $script:Report.Add([pscustomobject]@{ Step = $script:StageTitle; State = $State; Detail = $Detail })
}

function Show-Report {
    if ($script:Report.Count -eq 0) { return }
    Write-Host ''
    Write-Host '== Summary' -ForegroundColor Cyan
    foreach ($item in $script:Report) {
        $line = '  {0,-6} {1,-18} {2}' -f "[$($item.State)]", $item.Step, $item.Detail
        if ($item.State -eq 'ok')       { Write-Host $line -ForegroundColor Green }
        elseif ($item.State -eq 'fail') { Write-Host $line -ForegroundColor Red }
        else                            { Write-Host $line -ForegroundColor Yellow }
    }
}

function Confirm-Step([string]$Question, [bool]$Default = $true) {
    if ($Yes) { return $Default }
    $hint = '[Y/n]'
    if (-not $Default) { $hint = '[y/N]' }
    $answer = Read-Host "  $Question $hint"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $Default }
    return ($answer.Trim() -match '^(y|yes)$')
}

function Format-GB([double]$Value) {
    if ($Value -ge 10) { return ('{0:N0} GB' -f $Value) }
    return ('{0:N1} GB' -f $Value)
}

function Format-Duration([double]$Seconds) {
    if ($Seconds -lt 0 -or [double]::IsInfinity($Seconds) -or [double]::IsNaN($Seconds)) { return '?' }
    $span = [TimeSpan]::FromSeconds([math]::Round($Seconds))
    if ($span.TotalHours -ge 1) { return ('{0}h {1}m' -f [int][math]::Floor($span.TotalHours), $span.Minutes) }
    if ($span.TotalMinutes -ge 1) { return ('{0}m {1}s' -f $span.Minutes, $span.Seconds) }
    return ('{0}s' -f $span.Seconds)
}

# ----------------------------------------------------------------------------
# Hardware detection
# ----------------------------------------------------------------------------
function Test-Avx2 {
    try {
        if (-not ('QwenSetup.Cpu' -as [type])) {
            Add-Type -Namespace QwenSetup -Name Cpu -MemberDefinition '[DllImport("kernel32.dll")] public static extern bool IsProcessorFeaturePresent(uint feature);'
        }
        return [QwenSetup.Cpu]::IsProcessorFeaturePresent(40)   # PF_AVX2_INSTRUCTIONS_AVAILABLE
    } catch {
        return $null
    }
}

function Convert-RegMemory($Value) {
    if ($null -eq $Value) { return 0 }
    try {
        if ($Value -is [byte[]]) {
            if ($Value.Length -ge 8) { return [double][BitConverter]::ToUInt64($Value, 0) }
            if ($Value.Length -ge 4) { return [double][BitConverter]::ToUInt32($Value, 0) }
            return 0
        }
        $number = [double]$Value
        if ($number -lt 0) { $number = $number + 4294967296 }
        return $number
    } catch {
        return 0
    }
}

# Win32_VideoController caps AdapterRAM at 4 GB, so read the real figure from the display class key.
function Get-AdapterVramTable {
    $table = @{}
    try {
        $classKey = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
        $subKeys = @(Get-ChildItem -LiteralPath $classKey -ErrorAction SilentlyContinue)
        foreach ($sub in $subKeys) {
            if ($sub.PSChildName -notmatch '^\d{4}$') { continue }
            $props = Get-ItemProperty -LiteralPath $sub.PSPath -ErrorAction SilentlyContinue
            if (-not $props) { continue }
            $name = [string]$props.DriverDesc
            if ([string]::IsNullOrWhiteSpace($name)) { continue }
            $bytes = Convert-RegMemory $props.'HardwareInformation.qwMemorySize'
            if ($bytes -le 0) { $bytes = Convert-RegMemory $props.'HardwareInformation.MemorySize' }
            if (-not $table.ContainsKey($name) -or $table[$name] -lt $bytes) { $table[$name] = $bytes }
        }
    } catch {
        Write-Warn "Could not read VRAM sizes from the registry: $($_.Exception.Message)"
    }
    return $table
}

function Get-NvidiaSmiInfo {
    $ErrorActionPreference = 'Continue'
    $result = @()
    try {
        $exe = $null
        $cmd = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
        if ($cmd) { $exe = $cmd.Source }
        if (-not $exe) {
            $candidate = Join-Path $env:SystemRoot 'System32\nvidia-smi.exe'
            if (Test-Path -LiteralPath $candidate) { $exe = $candidate }
        }
        if (-not $exe) { return $result }
        $lines = @(& $exe '--query-gpu=name,memory.total,driver_version' '--format=csv,noheader,nounits')
        if ($LASTEXITCODE -ne 0) { return @() }
        foreach ($line in $lines) {
            $parts = @(([string]$line).Split(',') | ForEach-Object { $_.Trim() })
            if ($parts.Count -lt 3) { continue }
            $mib = 0.0
            if (-not [double]::TryParse($parts[1], [ref]$mib)) { continue }
            $driver = $null
            if ($parts[2] -match '^\d+\.\d+') { $driver = [version]$Matches[0] }
            $result += [pscustomobject]@{ Name = $parts[0]; VramGB = [math]::Round($mib / 1024, 1); Driver = $driver }
        }
    } catch {
        return @()
    }
    return $result
}

# WMI reports NVIDIA drivers as e.g. 32.0.15.6636, which is driver 566.36.
function Convert-NvidiaWmiVersion([string]$WmiVersion) {
    $digits = $WmiVersion -replace '[^0-9]', ''
    if ($digits.Length -lt 5) { return $null }
    $tail = $digits.Substring($digits.Length - 5)
    try { return [version]('{0}.{1}' -f $tail.Substring(0, 3), $tail.Substring(3, 2)) } catch { return $null }
}

function Get-GpuList {
    $gpus = @()
    $vramTable = Get-AdapterVramTable
    if ($vramTable -isnot [hashtable]) { $vramTable = @{} }
    $controllers = @(Get-CimInstance -ClassName Win32_VideoController -ErrorAction SilentlyContinue)
    $smi = @(Get-NvidiaSmiInfo)

    # NVIDIA cards: trust nvidia-smi when it is there.
    foreach ($card in $smi) {
        $usable = $true
        $reason = 'CUDA'
        if ($card.Driver -and $card.Driver -lt $MinNvidiaDriver) {
            $usable = $false
            $reason = "driver $($card.Driver) is older than $MinNvidiaDriver. Update it; if this card cannot take a newer driver, Ollama cannot use it"
        }
        $gpus += [pscustomobject]@{ Name = $card.Name; Vendor = 'NVIDIA'; VramGB = $card.VramGB; Usable = $usable; Reason = $reason }
    }

    foreach ($ctl in $controllers) {
        $name = [string]$ctl.Name
        if ([string]::IsNullOrWhiteSpace($name)) { continue }

        $bytes = 0.0
        if ($vramTable.ContainsKey($name)) { $bytes = [double]$vramTable[$name] }
        if ($bytes -le 0 -and $ctl.AdapterRAM) { $bytes = [double]$ctl.AdapterRAM }
        $vram = [math]::Round($bytes / 1GB, 1)

        if ($name -match 'NVIDIA') {
            if ($smi.Count -gt 0) { continue }   # already listed above
            $driver = Convert-NvidiaWmiVersion ([string]$ctl.DriverVersion)
            $usable = $true
            $reason = 'CUDA (nvidia-smi not found, figures read from Windows)'
            if ($driver -and $driver -lt $MinNvidiaDriver) {
                $usable = $false
                $reason = "driver $driver is older than $MinNvidiaDriver. Update it; if this card cannot take a newer driver, Ollama cannot use it"
            }
            $gpus += [pscustomobject]@{ Name = $name; Vendor = 'NVIDIA'; VramGB = $vram; Usable = $usable; Reason = $reason }
            continue
        }

        $integrated = ($name -match 'Intel\(R\).*(UHD|HD|Iris)') -or ($name -match 'Radeon(\(TM\))? Graphics\s*$') -or ($name -match 'Vega \d+ Graphics')

        if ($name -match 'AMD|Radeon') {
            if ($integrated -or $vram -lt 3) {
                $gpus += [pscustomobject]@{ Name = $name; Vendor = 'AMD'; VramGB = $vram; Usable = $false; Reason = 'integrated graphics, treated as CPU only' }
            } else {
                $gpus += [pscustomobject]@{ Name = $name; Vendor = 'AMD'; VramGB = $vram; Usable = $true; Reason = 'ROCm or Vulkan' }
            }
            continue
        }

        if ($name -match 'Intel') {
            if ($name -match 'Arc' -and -not $integrated -and $vram -ge 3) {
                $gpus += [pscustomobject]@{ Name = $name; Vendor = 'Intel'; VramGB = $vram; Usable = $true; Reason = 'Vulkan, not guaranteed. The test prompt will show whether it is used' }
            } else {
                $gpus += [pscustomobject]@{ Name = $name; Vendor = 'Intel'; VramGB = $vram; Usable = $false; Reason = 'integrated graphics, treated as CPU only' }
            }
            continue
        }
        # Anything else (basic display, remote or virtual adapters) is ignored.
    }
    return $gpus
}

function Get-FreeSpaceGB([string]$Path) {
    try {
        $root = [System.IO.Path]::GetPathRoot([System.IO.Path]::GetFullPath($Path))
        $drive = New-Object System.IO.DriveInfo $root
        return [math]::Round($drive.AvailableFreeSpace / 1GB, 1)
    } catch {
        return $null
    }
}

# ----------------------------------------------------------------------------
# Model fit
# ----------------------------------------------------------------------------
function Get-ModelNeedGB([double]$SizeGB) {
    # Weights plus headroom for context and runtime at Ollama's default context size.
    return [math]::Round(($SizeGB * 1.1) + 1.5, 1)
}

function Get-ModelFit([double]$SizeGB, [double]$VramGB, [double]$RamGB) {
    $need = Get-ModelNeedGB $SizeGB
    if ($VramGB -gt 0 -and $need -le $VramGB)                { return 'GPU' }
    if ($VramGB -gt 0 -and $need -le ($VramGB + $RamGB - 6)) { return 'GPU+CPU' }
    if ($need -le ($RamGB - 4))                              { return 'CPU' }
    return 'too big'
}

function Get-Recommendation($Rows, [double]$VramGB, [double]$RamGB) {
    $ranked = @($Rows | Where-Object { $_.Rank -gt 0 } | Sort-Object Rank -Descending)
    foreach ($row in $ranked) {
        if ($row.Fit -eq 'GPU') { return $row }
    }
    foreach ($row in $ranked) {
        if ($row.CpuMinRam -gt 0 -and $RamGB -ge ($row.CpuMinRam - 0.5) -and $row.Fit -ne 'too big') { return $row }
    }
    return ($ranked | Select-Object -Last 1)
}

# ----------------------------------------------------------------------------
# Ollama
# ----------------------------------------------------------------------------
function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user    = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($machine, $user) | Where-Object { $_ }) -join ';'
}

function Find-Ollama {
    $cmd = Get-Command ollama.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidate = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
    if (Test-Path -LiteralPath $candidate) { return $candidate }
    return $null
}

function Get-OllamaVersion {
    try {
        $reply = Invoke-RestMethod -Uri "$Api/api/version" -TimeoutSec 3
        if ([string]$reply.version -match '^\d+(\.\d+){1,3}') { return [version]$Matches[0] }
    } catch { }
    return $null
}

function Wait-OllamaApi([int]$Seconds) {
    $watch = [Diagnostics.Stopwatch]::StartNew()
    while ($watch.Elapsed.TotalSeconds -lt $Seconds) {
        if (Get-OllamaVersion) { Clear-Task; return $true }
        Show-Task 'Waiting for Ollama to start' ('{0}s of up to {1}s' -f [int]$watch.Elapsed.TotalSeconds, $Seconds) ([int](100 * $watch.Elapsed.TotalSeconds / $Seconds))
        Start-Sleep -Milliseconds 750
    }
    Clear-Task
    return $false
}

function Stop-Ollama {
    Write-Info 'Stopping Ollama...'
    Get-Process -Name 'ollama app', 'ollama' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
}

function Start-Ollama([string]$Exe) {
    if (Get-OllamaVersion) { return $true }
    Write-Info 'Starting the Ollama server...'
    Start-Process -FilePath $Exe -ArgumentList 'serve' -WindowStyle Hidden | Out-Null
    return (Wait-OllamaApi 45)
}

function Save-FileWithProgress([string]$Url, [string]$Path, [string]$Label) {
    $request = [System.Net.HttpWebRequest]::Create($Url)
    $request.UserAgent = 'Install-Qwen/1.1'
    $request.Timeout = 30000
    $request.ReadWriteTimeout = 120000
    $response = $request.GetResponse()
    try {
        $total = [double]$response.ContentLength
        $source = $response.GetResponseStream()
        $target = [System.IO.File]::Create($Path)
        try {
            $buffer = New-Object byte[] 1048576
            $done = 0.0
            $watch = [Diagnostics.Stopwatch]::StartNew()
            $lastTick = -1000
            while ($true) {
                $read = $source.Read($buffer, 0, $buffer.Length)
                if ($read -le 0) { break }
                $target.Write($buffer, 0, $read)
                $done += $read
                if (($watch.ElapsedMilliseconds - $lastTick) -ge 300) {
                    $lastTick = $watch.ElapsedMilliseconds
                    $seconds = [math]::Max($watch.Elapsed.TotalSeconds, 0.001)
                    $rate = $done / $seconds
                    if ($total -gt 0) {
                        $eta = Format-Duration (($total - $done) / [math]::Max($rate, 1))
                        $status = '{0:N0} MB of {1:N0} MB   {2:N1} MB/s   about {3} left' -f ($done / 1MB), ($total / 1MB), ($rate / 1MB), $eta
                        Show-Task $Label $status ([int](100 * $done / $total))
                    } else {
                        Show-Task $Label ('{0:N0} MB   {1:N1} MB/s' -f ($done / 1MB), ($rate / 1MB))
                    }
                }
            }
            $elapsed = Format-Duration $watch.Elapsed.TotalSeconds
            Write-Ok ('Downloaded {0:N0} MB in {1}' -f ($done / 1MB), $elapsed)
        } finally {
            $target.Dispose()
            $source.Dispose()
            Clear-Task
        }
    } finally {
        $response.Close()
    }
}

function Install-Ollama {
    $target = Join-Path $env:TEMP 'OllamaSetup.exe'
    Write-Info "Downloading the Ollama installer (about 1.5 GB) from $InstallerUrl"
    Save-FileWithProgress $InstallerUrl $target 'Downloading Ollama installer'

    Write-Info 'Checking the installer signature...'
    $signature = Get-AuthenticodeSignature -FilePath $target
    if ($signature.Status -ne 'Valid') {
        Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
        throw "Installer signature is '$($signature.Status)', not Valid. Nothing was installed."
    }
    $subject = [string]$signature.SignerCertificate.Subject
    if ($subject -notmatch 'Ollama') {
        Write-Warn "Installer is validly signed, but not by a name containing 'Ollama': $subject"
        if ($Yes -or -not (Confirm-Step 'Run it anyway?' $false)) {
            Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
            throw 'Installer signer was not recognised. Nothing was installed.'
        }
    } else {
        Write-Ok "Installer signature valid ($subject)"
    }

    Write-Info 'Installing Ollama silently (no admin rights needed)...'
    # Polling instead of -Wait: -Wait would also wait on the tray app the installer launches.
    $process = Start-Process -FilePath $target -ArgumentList '/SP-', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -PassThru
    $null = $process.Handle
    $watch = [Diagnostics.Stopwatch]::StartNew()
    while (-not $process.HasExited) {
        Show-Task 'Installing Ollama' ('Running installer... {0} elapsed' -f (Format-Duration $watch.Elapsed.TotalSeconds))
        Start-Sleep -Milliseconds 500
    }
    Clear-Task
    if ($process.ExitCode -ne 0) { throw "Ollama installer exited with code $($process.ExitCode)." }
    Write-Ok ('Installer finished in {0}' -f (Format-Duration $watch.Elapsed.TotalSeconds))
    Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
    Update-SessionPath
}

function Get-InstalledModels {
    try {
        $reply = Invoke-RestMethod -Uri "$Api/api/tags" -TimeoutSec 10
        return @($reply.models | ForEach-Object { [string]$_.name })
    } catch {
        return @()
    }
}

# Sends the test prompt without blocking, so a progress line can tick while the model loads.
function Invoke-Generate([string]$Tag, [bool]$DisableThinking) {
    Add-Type -AssemblyName System.Net.Http
    $body = @{ model = $Tag; prompt = 'In one short sentence, say hello and name the model family you belong to.'; stream = $false; options = @{ num_predict = 200 } }
    if ($DisableThinking) { $body['think'] = $false }
    $json = $body | ConvertTo-Json -Depth 5

    $client = New-Object System.Net.Http.HttpClient
    try {
        $client.Timeout = [TimeSpan]::FromMinutes(20)
        $content = New-Object System.Net.Http.StringContent($json, [System.Text.Encoding]::UTF8, 'application/json')
        $task = $client.PostAsync("$Api/api/generate", $content)
        $watch = [Diagnostics.Stopwatch]::StartNew()
        while (-not $task.IsCompleted) {
            Show-Task "Testing $Tag" ('Loading the model and generating a reply... {0} elapsed' -f (Format-Duration $watch.Elapsed.TotalSeconds))
            Start-Sleep -Milliseconds 250
        }
        Clear-Task
        if ($task.IsCanceled) { throw 'The test prompt timed out after 20 minutes.' }
        if ($task.IsFaulted)  { throw $task.Exception.GetBaseException().Message }
        $response = $task.Result
        $text = $response.Content.ReadAsStringAsync().Result
        if (-not $response.IsSuccessStatusCode) { throw "HTTP $([int]$response.StatusCode): $text" }
        return ($text | ConvertFrom-Json)
    } finally {
        Clear-Task
        $client.Dispose()
    }
}

function Test-Model([string]$Tag) {
    Write-Info "Loading $Tag and sending a test prompt (first load can take a minute)..."
    $reply = $null
    try {
        $reply = Invoke-Generate $Tag $true
    } catch {
        Write-Info 'Retrying without the thinking switch...'
        try { $reply = Invoke-Generate $Tag $false } catch {
            Write-Bad "Test prompt failed for ${Tag}: $($_.Exception.Message)"
            return "test prompt failed: $($_.Exception.Message)"
        }
    }

    $text = ([string]$reply.response).Trim()
    if (-not $text -and $reply.thinking) { $text = '(model was still thinking) ' + ([string]$reply.thinking).Trim() }
    if ($text.Length -gt 300) { $text = $text.Substring(0, 300) + '...' }
    Write-Ok "Reply: $text"

    $summary = "$Tag replied"
    if ($reply.eval_count -and $reply.eval_duration) {
        $speed = [math]::Round(([double]$reply.eval_count) / (([double]$reply.eval_duration) / 1e9), 1)
        Write-Ok "Speed: $speed tokens/sec"
        $summary = "$Tag at $speed tokens/sec"
        if ($speed -lt 3) { Write-Warn 'That is slow for chatting. Consider a smaller model from the menu.' }
    }

    try {
        $ps = Invoke-RestMethod -Uri "$Api/api/ps" -TimeoutSec 10
        $loaded = @($ps.models | Where-Object { $_.name -eq $Tag -or $_.model -eq $Tag }) | Select-Object -First 1
        if ($loaded -and $loaded.size) {
            $pct = [math]::Round(100 * ([double]$loaded.size_vram) / ([double]$loaded.size))
            if ($pct -ge 99)    { Write-Ok 'Running 100% on the GPU.'; $summary += ', 100% GPU' }
            elseif ($pct -gt 0) { Write-Warn "Split: $pct% on GPU, the rest on CPU. It works but a smaller model would be faster."; $summary += ", $pct% GPU" }
            else                { Write-Info 'Running on CPU.'; $summary += ', CPU' }
        }
    } catch { }
    return $summary
}

# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
function Invoke-Setup {
    # ---- 1. Hardware -------------------------------------------------------
    Start-Stage 1 'Hardware check'

    if (-not [Environment]::Is64BitOperatingSystem) { throw '32-bit Windows is not supported by Ollama.' }

    Show-Task 'Checking hardware' 'Windows version' 10
    $os = Get-CimInstance -ClassName Win32_OperatingSystem
    $build = [int]$os.BuildNumber
    if ($build -ge $MinWindowsBuild) {
        Write-Ok "$($os.Caption) (build $build)"
    } else {
        Write-Warn "$($os.Caption) (build $build). Ollama asks for Windows 10 22H2 (build $MinWindowsBuild) or newer; it may not run."
    }

    Show-Task 'Checking hardware' 'Processor' 30
    $processors = @(Get-CimInstance -ClassName Win32_Processor)
    $cores = [int]($processors | Measure-Object -Property NumberOfCores -Sum).Sum
    Write-Ok "CPU: $(([string]$processors[0].Name).Trim()) ($cores cores)"
    $avx2 = Test-Avx2
    if ($avx2 -eq $false) { Write-Warn 'CPU has no AVX2. Models will still run, but CPU inference will be noticeably slower.' }

    Show-Task 'Checking hardware' 'Memory' 50
    $ramGB = [math]::Round((Get-CimInstance -ClassName Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
    if ($ramGB -ge 8) { Write-Ok "RAM: $(Format-GB $ramGB)" } else { Write-Warn "RAM: $(Format-GB $ramGB). Only the smallest models will be comfortable." }

    Show-Task 'Checking hardware' 'Graphics cards' 70
    $gpus = @(Get-GpuList)
    $vramGB = 0.0
    $gpuSummary = 'no usable GPU (CPU only)'
    if ($gpus.Count -eq 0) {
        Write-Info 'GPU: none detected. Models will run on the CPU.'
    } else {
        foreach ($gpu in $gpus) {
            if ($gpu.Usable) {
                Write-Ok "GPU: $($gpu.Name), $(Format-GB $gpu.VramGB) VRAM ($($gpu.Reason))"
                $vramGB += $gpu.VramGB
                $gpuSummary = "$($gpu.Name) $(Format-GB $gpu.VramGB)"
            } else {
                Write-Warn "GPU: $($gpu.Name), $(Format-GB $gpu.VramGB). Not usable: $($gpu.Reason)."
            }
        }
        if ($vramGB -le 0) { Write-Info 'No usable GPU, so models will run on the CPU.' }
    }

    Show-Task 'Checking hardware' 'Disk space' 90
    if ($ModelsDir) {
        $modelsPath = $ModelsDir
    } elseif ($env:OLLAMA_MODELS) {
        $modelsPath = $env:OLLAMA_MODELS
    } else {
        $modelsPath = Join-Path $env:USERPROFILE '.ollama\models'
    }
    $freeGB = Get-FreeSpaceGB $modelsPath
    if ($null -ne $freeGB) { Write-Ok "Disk: $(Format-GB $freeGB) free where models will be stored ($modelsPath)" }
    else { Write-Warn "Could not read free space for $modelsPath" }
    Clear-Task
    Add-Report 'ok' "$(Format-GB $ramGB) RAM, $gpuSummary"

    # ---- 2. Model choice ---------------------------------------------------
    Start-Stage 2 'Choose models'

    $rows = @()
    $index = 0
    foreach ($entry in $Catalog) {
        $index++
        $rows += [pscustomobject]@{
            Index     = $index
            Tag       = $entry.Tag
            SizeGB    = $entry.SizeGB
            Rank      = $entry.Rank
            CpuMinRam = $entry.CpuMinRam
            Note      = $entry.Note
            Fit       = (Get-ModelFit $entry.SizeGB $vramGB $ramGB)
        }
    }
    $recommended = Get-Recommendation $rows $vramGB $ramGB

    Write-Host ''
    Write-Host ('   {0,-2} {1,-20} {2,-8} {3,-8} {4}' -f '#', 'Model', 'Download', 'Fit', 'Notes')
    foreach ($row in $rows) {
        $marker = ' '
        if ($row.Tag -eq $recommended.Tag) { $marker = '*' }
        $line = ' {0} {1,-2} {2,-20} {3,-8} {4,-8} {5}' -f $marker, $row.Index, $row.Tag, (Format-GB $row.SizeGB), $row.Fit, $row.Note
        if ($row.Tag -eq $recommended.Tag) { Write-Host $line -ForegroundColor Green }
        elseif ($row.Fit -eq 'too big')    { Write-Host $line -ForegroundColor DarkGray }
        else                               { Write-Host $line }
    }
    Write-Host ''
    Write-Host "   * recommended for this machine: $($recommended.Tag)"
    Write-Host '   Fit: GPU = fully in VRAM, GPU+CPU = split (slower), CPU = system RAM only.'

    if ($CheckOnly) {
        Add-Report 'ok' "recommended $($recommended.Tag) (check only, nothing installed)"
        return
    }

    $chosen = @()
    if ($Model) {
        $chosen = @($Model | ForEach-Object { $_.Split(',') } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    } elseif ($Yes) {
        $chosen = @($recommended.Tag)
    } else {
        Hide-Progress
        Write-Host ''
        $answer = Read-Host "  Numbers to install, comma separated (Enter = $($recommended.Index), $($recommended.Tag))"
        if ([string]::IsNullOrWhiteSpace($answer)) {
            $chosen = @($recommended.Tag)
        } else {
            foreach ($piece in $answer.Split(',')) {
                $piece = $piece.Trim()
                if (-not $piece) { continue }
                $number = 0
                if ([int]::TryParse($piece, [ref]$number)) {
                    $picked = $rows | Where-Object { $_.Index -eq $number }
                    if ($picked) { $chosen += $picked.Tag } else { Write-Warn "No model number $number, skipped." }
                } else {
                    $chosen += $piece    # typed a tag directly
                }
            }
        }
    }
    $chosen = @($chosen | Select-Object -Unique)
    if ($chosen.Count -eq 0) { throw 'No model selected.' }

    foreach ($tag in $chosen) {
        $row = $rows | Where-Object { $_.Tag -eq $tag }
        if ($row -and $row.Fit -eq 'too big') {
            Write-Warn "$tag does not fit in this machine's memory. It will be very slow or fail to load."
            if ($Model) { continue }    # asked for by name, so respect it
            if (-not (Confirm-Step "Download $tag anyway?" $false)) { $chosen = @($chosen | Where-Object { $_ -ne $tag }) }
        }
    }
    if ($chosen.Count -eq 0) { throw 'Nothing left to install.' }
    Write-Ok "Will install: $($chosen -join ', ')"
    Add-Report 'ok' ($chosen -join ', ')

    # ---- 3. Ollama ---------------------------------------------------------
    Start-Stage 3 'Ollama runtime'

    $restartNeeded = $false
    if ($ModelsDir) {
        if (-not (Test-Path -LiteralPath $ModelsDir)) { New-Item -ItemType Directory -Path $ModelsDir -Force | Out-Null }
        $current = [Environment]::GetEnvironmentVariable('OLLAMA_MODELS', 'User')
        if ($current -ne $ModelsDir) {
            [Environment]::SetEnvironmentVariable('OLLAMA_MODELS', $ModelsDir, 'User')
            $restartNeeded = $true
            Write-Ok "Model folder set to $ModelsDir (OLLAMA_MODELS)"
        }
        $env:OLLAMA_MODELS = $ModelsDir
    }

    $ollama = Find-Ollama
    if (-not $ollama) {
        Write-Info 'Ollama is not installed yet.'
        $appFree = Get-FreeSpaceGB $env:LOCALAPPDATA
        if ($null -ne $appFree -and $appFree -lt 6) { throw "Only $(Format-GB $appFree) free on the system drive; Ollama needs about 6 GB to download and install." }
        Install-Ollama
        $ollama = Find-Ollama
        if (-not $ollama) { throw 'Ollama installed but ollama.exe was not found. Open a new terminal and re-run this script.' }
        Write-Ok "Ollama installed at $ollama"
        # The installer starts the Ollama app itself; give it a moment before we try to.
        $null = Wait-OllamaApi 20
        $restartNeeded = $false
    } else {
        Write-Ok "Ollama found at $ollama"
    }

    if ($restartNeeded) { Stop-Ollama }
    if (-not (Start-Ollama $ollama)) { throw "Ollama did not answer on $Api. Start 'Ollama' from the Start menu and re-run." }

    $version = Get-OllamaVersion
    if ($version -and $version -lt $MinOllama) {
        Write-Warn "Ollama $version is older than $MinOllama, which the newer Qwen tags need."
        if (Confirm-Step 'Update Ollama now?' $true) {
            Stop-Ollama
            Install-Ollama
            $ollama = Find-Ollama
            $null = Wait-OllamaApi 20
            if (-not (Start-Ollama $ollama)) { throw 'Ollama did not come back after the update. Start it from the Start menu and re-run.' }
            $version = Get-OllamaVersion
        }
    }
    Write-Ok "Ollama $version is running at $Api"
    Add-Report 'ok' "Ollama $version"

    # ---- 4. Download -------------------------------------------------------
    Start-Stage 4 'Download models'

    $present = @(Get-InstalledModels)
    $totalGB = 0.0
    foreach ($tag in $chosen) {
        if ($present -contains $tag) { continue }
        $row = $rows | Where-Object { $_.Tag -eq $tag }
        if ($row) { $totalGB += $row.SizeGB }
    }
    $freeGB = Get-FreeSpaceGB $modelsPath
    if ($null -ne $freeGB -and $totalGB -gt 0 -and $freeGB -lt ($totalGB + 2)) {
        throw "Need about $(Format-GB ($totalGB + 2)) but only $(Format-GB $freeGB) is free at $modelsPath. Re-run with -ModelsDir <folder on a bigger drive>, or pick a smaller model."
    }

    $ready = @()
    $failed = @()
    $position = 0
    foreach ($tag in $chosen) {
        $position++
        if ($present -contains $tag) {
            Write-Ok "Model $position of $($chosen.Count): $tag is already downloaded"
            $ready += $tag
            continue
        }
        Write-Info "Model $position of $($chosen.Count): pulling $tag (Ollama shows its own progress bar below)"
        Hide-Progress    # keep the PowerShell bar out of the way of Ollama's own
        $watch = [Diagnostics.Stopwatch]::StartNew()
        & $ollama pull $tag
        $code = $LASTEXITCODE
        Show-Overall
        if ($code -eq 0) {
            Write-Ok ('{0} downloaded in {1}' -f $tag, (Format-Duration $watch.Elapsed.TotalSeconds))
            $ready += $tag
        } else {
            Write-Bad "Could not pull $tag (exit code $code). Check the tag at https://ollama.com/library and your connection."
            $failed += $tag
        }
    }
    if ($ready.Count -eq 0) { throw "No models were downloaded (failed: $($failed -join ', '))." }
    if ($failed.Count -gt 0) { Add-Report 'warn' "ready: $($ready -join ', '); failed: $($failed -join ', ')" }
    else                     { Add-Report 'ok' ($ready -join ', ') }

    # ---- 5. Test -----------------------------------------------------------
    Start-Stage 5 'Test run'
    if ($SkipTest) {
        Write-Info 'Skipped (-SkipTest).'
        Add-Report 'skip' 'not run'
    } else {
        $outcome = Test-Model $ready[0]
        if ($outcome -like 'test prompt failed*') { Add-Report 'warn' $outcome } else { Add-Report 'ok' $outcome }
    }

    Hide-Progress
    Write-Host ''
    Write-Host '== Ready' -ForegroundColor Cyan
    Write-Host "  Chat in a terminal:    ollama run $($ready[0])"
    Write-Host '  Chat in a window:      open "Ollama" from the Start menu'
    Write-Host "  API for your own code: $Api  (OpenAI-compatible at $Api/v1)"
    Write-Host '  List / remove models:  ollama list   |   ollama rm <tag>'
    Write-Host '  Try another size:      re-run this script, or  ollama pull <tag>'

    $script:ChatTag = $ready[0]
    $script:ChatExe = $ollama
}

# ----------------------------------------------------------------------------
# Entry point: log everything, show what failed, keep the window open.
# ----------------------------------------------------------------------------
$exitCode = 0
$script:ChatTag = $null
$script:ChatExe = $null

$logFolder = $PSScriptRoot
if (-not $logFolder) { $logFolder = $env:TEMP }
$script:LogPath = Join-Path $logFolder 'Install-Qwen.log'
$transcribing = $false
try {
    Start-Transcript -Path $script:LogPath -Force | Out-Null
    $transcribing = $true
} catch {
    try {
        $script:LogPath = Join-Path $env:TEMP 'Install-Qwen.log'
        Start-Transcript -Path $script:LogPath -Force | Out-Null
        $transcribing = $true
    } catch {
        $script:LogPath = $null
    }
}

Write-Host ''
Write-Host 'Qwen local setup for Windows' -ForegroundColor White
Write-Host '----------------------------'
Write-Host "PowerShell $($PSVersionTable.PSVersion)   $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
if ($script:LogPath) { Write-Host "Log file: $($script:LogPath)" }

try {
    Invoke-Setup
} catch {
    $exitCode = 1
    $failure = $_
    try { Hide-Progress } catch { }
    Add-Report 'fail' $failure.Exception.Message
    Write-Host ''
    Write-Host '== SETUP FAILED' -ForegroundColor Red
    Write-Host "  During step $($script:StageNumber) of ${StageCount}: $($script:StageTitle)" -ForegroundColor Red
    Write-Host "  Error:  $($failure.Exception.Message)" -ForegroundColor Red
    if ($failure.InvocationInfo -and $failure.InvocationInfo.ScriptLineNumber) {
        Write-Host "  Where:  line $($failure.InvocationInfo.ScriptLineNumber): $(([string]$failure.InvocationInfo.Line).Trim())"
    }
    if ($failure.ScriptStackTrace) {
        Write-Host '  Trace:'
        foreach ($frame in ([string]$failure.ScriptStackTrace).Split("`n")) { Write-Host "    $($frame.Trim())" }
    }
    Write-Host "  Type:   $($failure.Exception.GetType().FullName)"
}

try { Hide-Progress } catch { }
try { Show-Report } catch { }

if ($script:LogPath) {
    Write-Host ''
    Write-Host "Full log saved to: $($script:LogPath)"
}

if ($exitCode -eq 0 -and $script:ChatTag -and -not $CheckOnly) {
    if ($Chat -or ((-not $Yes) -and (Confirm-Step "Start chatting with $($script:ChatTag) now? (type /bye to leave)" $true))) {
        & $script:ChatExe run $script:ChatTag
    }
}

if ($transcribing) { try { Stop-Transcript | Out-Null } catch { } }

if (-not $NoPause -and -not $Yes) {
    Write-Host ''
    $null = Read-Host 'Press Enter to close this window'
}
exit $exitCode
