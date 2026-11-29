#Requires -Version 5.1
<#
.SYNOPSIS
    One-shot Qwen-Image-2.1 setup for Windows: hardware check, ComfyUI install, model download, workflows, test start.

.DESCRIPTION
    Qwen-Image-2.1 is one model that both creates images from text and edits existing images.
    It runs inside ComfyUI, so this script sets up a self-contained ComfyUI and everything the model needs.

    1. Checks Windows build, CPU, RAM, GPU (vendor, VRAM, driver) and free disk space.
    2. Lets you pick Turbo (8 steps, fast), Base (25 steps, best quality) or both.
    3. Downloads and unpacks the official ComfyUI portable build that matches your GPU.
    4. Downloads the model, text encoder and VAE into the right ComfyUI folders (resumable).
    5. Saves the official create / edit workflows so they appear in ComfyUI's Workflows panel.
    6. Starts ComfyUI and confirms which device it is running on.

    Safe to re-run: it skips anything already installed or downloaded and resumes partial downloads.
    Everything shown on screen is also written to Install-QwenImage.log next to this script.
    The window stays open at the end, on success or failure, until you press Enter.

    Easiest way to start it: double-click Install-QwenImage.cmd (kept in the same folder).

    LICENSE NOTE: the Qwen-Image-2.1 weights are under the Qwen Research License (research and
    evaluation use; commercial use needs a separate licence from Alibaba). ComfyUI itself is GPL-3.0.

.PARAMETER InstallDir
    Where everything goes. Default: %USERPROFILE%\QwenImage. Needs roughly 30 to 40 GB. Keep the path short.

.PARAMETER Variant
    Turbo, Base or Both. Skips the menu.

.PARAMETER PromptEnhancer
    Also download the two optional prompt-enhancer text encoders (about 19 GB extra).

.PARAMETER ForceCpu
    Ignore any GPU and set up CPU-only mode (very slow, but works anywhere).

.PARAMETER CheckOnly
    Hardware report and verdict only. Installs and downloads nothing.

.PARAMETER Yes
    No prompts. Accepts the recommended variant unless -Variant is given. Does not pause at the end.

.PARAMETER NoLaunch
    Do not start ComfyUI at the end.

.PARAMETER NoPause
    Do not wait for Enter at the end (the .cmd launcher uses this and pauses itself).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\Install-QwenImage.ps1 -CheckOnly

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\Install-QwenImage.ps1 -InstallDir D:\AI\QwenImage -Variant Turbo

.NOTES
    File names and URLs checked against docs.comfy.org and huggingface.co/Comfy-Org/Qwen-Image-2.1 on 2026-11-30.
    To remove everything: delete the install folder. Nothing is installed system-wide.
#>
[CmdletBinding()]
param(
    [string]$InstallDir,
    [ValidateSet('Turbo', 'Base', 'Both')]
    [string]$Variant,
    [switch]$PromptEnhancer,
    [switch]$ForceCpu,
    [switch]$CheckOnly,
    [switch]$Yes,
    [switch]$NoLaunch,
    [switch]$NoPause
)

$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }

# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
$ComfyApi        = 'http://127.0.0.1:8188'
$ComfyBaseUrl    = 'https://github.com/Comfy-Org/ComfyUI/releases/latest/download'
$ModelBaseUrl    = 'https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main'
$WorkflowBaseUrl = 'https://raw.githubusercontent.com/Comfy-Org/workflow_templates/main/templates'
$SevenZipUrl     = 'https://www.7-zip.org/a/7zr.exe'
$MinWindowsBuild = 19045      # Windows 10 22H2
$MinGpuVramGB    = 6          # below this the GPU is not worth using for a 7B image model
$StageCount      = 6

# ComfyUI portable packages by backend.
$Packages = @{
    'nvidia'       = [pscustomobject]@{ File = 'ComfyUI_windows_portable_nvidia.7z';       Launcher = 'run_nvidia_gpu.bat'; Label = 'NVIDIA (CUDA 13.0)' }
    'nvidia_cu126' = [pscustomobject]@{ File = 'ComfyUI_windows_portable_nvidia_cu126.7z'; Launcher = 'run_nvidia_gpu.bat'; Label = 'NVIDIA older cards (CUDA 12.6)' }
    'amd'          = [pscustomobject]@{ File = 'ComfyUI_windows_portable_amd.7z';          Launcher = 'run_amd_gpu.bat';    Label = 'AMD (ROCm)' }
    'intel'        = [pscustomobject]@{ File = 'ComfyUI_windows_portable_intel.7z';        Launcher = 'run_intel_gpu.bat';  Label = 'Intel Arc' }
    'cpu'          = [pscustomobject]@{ File = 'ComfyUI_windows_portable_nvidia.7z';       Launcher = 'run_cpu.bat';        Label = 'CPU only' }
}

# Model files. Folder is relative to ComfyUI\models. SizeGB is approximate, used for the disk check.
$FileTurbo   = [pscustomobject]@{ Name = 'qwen_image_2.1_turbo_int8_convrot.safetensors'; Folder = 'diffusion_models'; SizeGB = 7.3; What = 'Turbo image model (8 steps)' }
$FileBase    = [pscustomobject]@{ Name = 'qwen_image_2.1_int8_convrot.safetensors';       Folder = 'diffusion_models'; SizeGB = 7.3; What = 'Base image model (25 steps)' }
$FileEncoder = [pscustomobject]@{ Name = 'qwen3vl_8b_int8_convrot.safetensors';           Folder = 'text_encoders';    SizeGB = 9.4; What = 'Text and image encoder' }
$FileVae     = [pscustomobject]@{ Name = 'qwen_image_2.1_vae_bf16.safetensors';           Folder = 'vae';              SizeGB = 0.5; What = 'VAE' }
$FilePeT2i   = [pscustomobject]@{ Name = 'qwen3.5_9b_qwen_image_2.1_pe_t2i.int8_convrot.safetensors'; Folder = 'text_encoders'; SizeGB = 9.5; What = 'Prompt enhancer (create)' }
$FilePeI2i   = [pscustomobject]@{ Name = 'qwen3.5_9b_qwen_image_2.1_pe_i2i.int8_convrot.safetensors'; Folder = 'text_encoders'; SizeGB = 9.5; What = 'Prompt enhancer (edit)' }

$WorkflowsTurbo = @('image_qwen_image_2_1_turbo_t2i.json', 'image_qwen_image_2_1_turbo_image_edit.json')
$WorkflowsBase  = @('image_qwen_image_2_1_t2i.json', 'image_qwen_image_2_1_image_edit.json', 'image_qwen_image_2_1_background_removal.json')

# Run state, used for the progress bar and the summary at the end.
$script:StageNumber = 0
$script:StageTitle  = 'Starting up'
$script:Report      = New-Object System.Collections.ArrayList
$script:LogPath     = $null
$script:Finished    = $null

# ----------------------------------------------------------------------------
# Output, status and progress helpers
# ----------------------------------------------------------------------------
function Write-Ok([string]$Text)   { Write-Host "  [ok]   $Text" -ForegroundColor Green }
function Write-Info([string]$Text) { Write-Host "  [..]   $Text" }
function Write-Warn([string]$Text) { Write-Host "  [warn] $Text" -ForegroundColor Yellow }
function Write-Bad([string]$Text)  { Write-Host "  [fail] $Text" -ForegroundColor Red }

function Show-Overall {
    $percent = [int](100 * ([math]::Max($script:StageNumber - 1, 0)) / $StageCount)
    Write-Progress -Id 0 -Activity 'Qwen-Image setup' -Status "Step $($script:StageNumber) of ${StageCount}: $($script:StageTitle)" -PercentComplete $percent
}

function Hide-Progress {
    Write-Progress -Id 1 -Activity 'Working' -Completed
    Write-Progress -Id 0 -Activity 'Qwen-Image setup' -Completed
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
    Hide-Progress
    $hint = '[Y/n]'
    if (-not $Default) { $hint = '[y/N]' }
    $answer = Read-Host "  $Question $hint"
    Show-Overall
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
            $result += [pscustomobject]@{ Name = $parts[0]; VramGB = [math]::Round($mib / 1024, 1); Driver = $parts[2] }
        }
    } catch {
        return @()
    }
    return $result
}

# Picks the ComfyUI build for an NVIDIA card, or $null when the card is too old for current PyTorch.
function Get-NvidiaBackend([string]$Name) {
    if ($Name -match 'Tesla K\d|GT[SX]? ?[1-7]\d\d\b|Quadro K|NVS') { return $null }
    if ($Name -match 'RTX|Tesla T4|\bL4\b|\bL40|\bA\d{2,4}\b') { return 'nvidia' }
    return 'nvidia_cu126'
}

function New-GpuEntry([string]$Name, [string]$Vendor, [double]$VramGB, [string]$Backend, [string]$Reason) {
    $usable = [bool]$Backend
    if ($usable -and $VramGB -lt $MinGpuVramGB) {
        $usable = $false
        $Backend = $null
        $Reason = "only $(Format-GB $VramGB) VRAM, under the $MinGpuVramGB GB this model needs to be worth running on a GPU"
    }
    return [pscustomobject]@{ Name = $Name; Vendor = $Vendor; VramGB = $VramGB; Backend = $Backend; Usable = $usable; Reason = $Reason }
}

function Get-GpuList {
    $gpus = @()
    $vramTable = Get-AdapterVramTable
    if ($vramTable -isnot [hashtable]) { $vramTable = @{} }
    $controllers = @(Get-CimInstance -ClassName Win32_VideoController -ErrorAction SilentlyContinue)
    $smi = @(Get-NvidiaSmiInfo)

    foreach ($card in $smi) {
        $backend = Get-NvidiaBackend $card.Name
        $reason = "driver $($card.Driver)"
        if (-not $backend) { $reason = 'too old for current PyTorch/CUDA builds, so ComfyUI cannot use it' }
        $gpus += New-GpuEntry $card.Name 'NVIDIA' $card.VramGB $backend $reason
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
            $backend = Get-NvidiaBackend $name
            $reason = 'nvidia-smi not found, figures read from Windows'
            if (-not $backend) { $reason = 'too old for current PyTorch/CUDA builds, so ComfyUI cannot use it' }
            $gpus += New-GpuEntry $name 'NVIDIA' $vram $backend $reason
            continue
        }

        $integrated = ($name -match 'Intel\(R\).*(UHD|HD|Iris)') -or ($name -match 'Radeon(\(TM\))? Graphics\s*$') -or ($name -match 'Vega \d+ Graphics')

        if ($name -match 'AMD|Radeon') {
            if ($integrated) { $gpus += New-GpuEntry $name 'AMD' $vram $null 'integrated graphics' }
            else             { $gpus += New-GpuEntry $name 'AMD' $vram 'amd' 'ROCm build; recent Radeon cards only' }
            continue
        }

        if ($name -match 'Intel') {
            if ($name -match 'Arc' -and -not $integrated) { $gpus += New-GpuEntry $name 'Intel' $vram 'intel' 'Intel build' }
            else                                          { $gpus += New-GpuEntry $name 'Intel' $vram $null 'integrated graphics' }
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
# Downloads (resumable, with progress)
# ----------------------------------------------------------------------------
function Save-FileOnce([string]$Url, [string]$PartPath, [string]$Label) {
    $existing = [long]0
    if (Test-Path -LiteralPath $PartPath) { $existing = [long](Get-Item -LiteralPath $PartPath).Length }

    $request = [System.Net.HttpWebRequest]::Create($Url)
    $request.UserAgent = 'Install-QwenImage/1.0'
    $request.Timeout = 30000
    $request.ReadWriteTimeout = 120000
    if ($existing -gt 0) { $request.AddRange($existing) }

    $response = $null
    try {
        $response = $request.GetResponse()
    } catch {
        $web = $_.Exception
        while ($web -and ($web -isnot [System.Net.WebException])) { $web = $web.InnerException }
        if ($web -and $web.Response -and $existing -gt 0 -and ([int]$web.Response.StatusCode -eq 416)) {
            $web.Response.Close()
            Remove-Item -LiteralPath $PartPath -Force -ErrorAction SilentlyContinue
            throw 'The partial file could not be resumed, starting that file again.'
        }
        throw
    }

    try {
        $append = ($existing -gt 0 -and ([int]$response.StatusCode -eq 206))
        if (-not $append) { $existing = [long]0 }
        $total = [double]$response.ContentLength
        if ($total -gt 0) { $total = $total + $existing }

        $mode = [System.IO.FileMode]::Create
        if ($append) { $mode = [System.IO.FileMode]::Append }
        $source = $response.GetResponseStream()
        $target = New-Object System.IO.FileStream($PartPath, $mode, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        try {
            $buffer = New-Object byte[] 1048576
            $done = [double]$existing
            $session = 0.0
            $watch = [Diagnostics.Stopwatch]::StartNew()
            $lastTick = -1000
            while ($true) {
                $read = $source.Read($buffer, 0, $buffer.Length)
                if ($read -le 0) { break }
                $target.Write($buffer, 0, $read)
                $done += $read
                $session += $read
                if (($watch.ElapsedMilliseconds - $lastTick) -ge 300) {
                    $lastTick = $watch.ElapsedMilliseconds
                    $rate = $session / [math]::Max($watch.Elapsed.TotalSeconds, 0.001)
                    if ($total -gt 0) {
                        $eta = Format-Duration (($total - $done) / [math]::Max($rate, 1))
                        $status = '{0:N0} MB of {1:N0} MB   {2:N1} MB/s   about {3} left' -f ($done / 1MB), ($total / 1MB), ($rate / 1MB), $eta
                        Show-Task $Label $status ([int](100 * $done / $total))
                    } else {
                        Show-Task $Label ('{0:N0} MB   {1:N1} MB/s' -f ($done / 1MB), ($rate / 1MB))
                    }
                }
            }
            if ($total -gt 0 -and $done -lt $total) {
                throw ('Connection closed early at {0:N0} of {1:N0} MB.' -f ($done / 1MB), ($total / 1MB))
            }
        } finally {
            $target.Dispose()
            $source.Dispose()
            Clear-Task
        }
    } finally {
        $response.Close()
    }
}

function Save-FileWithProgress([string]$Url, [string]$Path, [string]$Label) {
    $part = "$Path.part"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $attempt = 0
    while ($true) {
        $attempt++
        try {
            Save-FileOnce $Url $part $Label
            break
        } catch {
            if ($attempt -ge 5) { throw "Download failed after $attempt attempts: $Url  ($($_.Exception.Message))" }
            Write-Warn "Download interrupted: $($_.Exception.Message)"
            Write-Info "Retrying in 5 seconds and resuming where it stopped (attempt $($attempt + 1) of 5)..."
            Start-Sleep -Seconds 5
        }
    }
    if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Force }
    Move-Item -LiteralPath $part -Destination $Path
    $sizeMB = (Get-Item -LiteralPath $Path).Length / 1MB
    Write-Ok ('{0}: {1:N0} MB in {2}' -f (Split-Path -Leaf $Path), $sizeMB, (Format-Duration $watch.Elapsed.TotalSeconds))
}

# ----------------------------------------------------------------------------
# ComfyUI
# ----------------------------------------------------------------------------
function Find-ComfyRoot([string]$BaseDir) {
    if (-not (Test-Path -LiteralPath $BaseDir)) { return $null }
    if (Test-Path -LiteralPath (Join-Path $BaseDir 'ComfyUI\main.py')) { return $BaseDir }
    $folders = @(Get-ChildItem -LiteralPath $BaseDir -Directory -ErrorAction SilentlyContinue)
    foreach ($folder in $folders) {
        if (Test-Path -LiteralPath (Join-Path $folder.FullName 'ComfyUI\main.py')) { return $folder.FullName }
    }
    return $null
}

function Find-Launcher([string]$Root, [string]$FileName) {
    $direct = Join-Path $Root $FileName
    if (Test-Path -LiteralPath $direct) { return $direct }
    $advanced = Join-Path $Root (Join-Path 'advanced' $FileName)
    if (Test-Path -LiteralPath $advanced) { return $advanced }
    $found = Get-ChildItem -LiteralPath $Root -Filter $FileName -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.FullName }
    return $null
}

function Get-SevenZip([string]$ToolsDir) {
    $candidates = @()
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles '7-Zip\7z.exe') }
    if (${env:ProgramFiles(x86)}) { $candidates += (Join-Path ${env:ProgramFiles(x86)} '7-Zip\7z.exe') }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    $cmd = Get-Command 7z.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    $local = Join-Path $ToolsDir '7zr.exe'
    if (-not (Test-Path -LiteralPath $local)) {
        Write-Info "7-Zip is not installed, fetching the standalone extractor from $SevenZipUrl"
        Save-FileWithProgress $SevenZipUrl $local 'Downloading 7-Zip extractor'
    }
    return $local
}

function Get-ComfyStats {
    try {
        return (Invoke-RestMethod -Uri "$ComfyApi/system_stats" -TimeoutSec 4)
    } catch {
        return $null
    }
}

function Install-Comfy([string]$BaseDir, $Package) {
    $tools = Join-Path $BaseDir '_downloads'
    if (-not (Test-Path -LiteralPath $tools)) { New-Item -ItemType Directory -Path $tools -Force | Out-Null }

    $archive = Join-Path $tools $Package.File
    if (Test-Path -LiteralPath $archive) {
        Write-Ok "$($Package.File) is already downloaded"
    } else {
        Write-Info "Downloading ComfyUI portable: $($Package.File)"
        Save-FileWithProgress "$ComfyBaseUrl/$($Package.File)" $archive 'Downloading ComfyUI'
    }

    $sevenZip = Get-SevenZip $tools
    Write-Info "Unpacking with $sevenZip (this takes a few minutes; 7-Zip shows its own percentage below)"
    Hide-Progress
    $watch = [Diagnostics.Stopwatch]::StartNew()
    & $sevenZip 'x' $archive "-o$BaseDir" '-y' '-bsp1'
    $code = $LASTEXITCODE
    Show-Overall
    if ($code -ne 0) {
        Remove-Item -LiteralPath $archive -Force -ErrorAction SilentlyContinue
        throw "Unpacking ComfyUI failed (7-Zip exit code $code). The archive was removed; re-run to download it again."
    }
    Write-Ok ('Unpacked in {0}' -f (Format-Duration $watch.Elapsed.TotalSeconds))
    Remove-Item -LiteralPath $archive -Force -ErrorAction SilentlyContinue
}

# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
function Invoke-Setup {
    # ---- 1. Hardware -------------------------------------------------------
    Start-Stage 1 'Hardware check'

    if (-not [Environment]::Is64BitOperatingSystem) { throw '32-bit Windows is not supported.' }

    Show-Task 'Checking hardware' 'Windows version' 10
    $os = Get-CimInstance -ClassName Win32_OperatingSystem
    $build = [int]$os.BuildNumber
    if ($build -ge $MinWindowsBuild) { Write-Ok "$($os.Caption) (build $build)" }
    else { Write-Warn "$($os.Caption) (build $build). This is older than Windows 10 22H2; current PyTorch builds may not run." }

    Show-Task 'Checking hardware' 'Processor' 30
    $processors = @(Get-CimInstance -ClassName Win32_Processor)
    $cores = [int]($processors | Measure-Object -Property NumberOfCores -Sum).Sum
    Write-Ok "CPU: $(([string]$processors[0].Name).Trim()) ($cores cores)"

    Show-Task 'Checking hardware' 'Memory' 50
    $ramGB = [math]::Round((Get-CimInstance -ClassName Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
    if ($ramGB -ge 31)     { Write-Ok "RAM: $(Format-GB $ramGB)" }
    elseif ($ramGB -ge 15) { Write-Warn "RAM: $(Format-GB $ramGB). Workable but tight: the encoder and image model are about 17 GB together, so expect swapping. Close other apps." }
    else                   { Write-Warn "RAM: $(Format-GB $ramGB). Too little for this model; it will very likely run out of memory." }

    Show-Task 'Checking hardware' 'Graphics cards' 70
    $gpus = @(Get-GpuList)
    $best = $null
    foreach ($gpu in $gpus) {
        if ($gpu.Usable) {
            Write-Ok "GPU: $($gpu.Name), $(Format-GB $gpu.VramGB) VRAM ($($gpu.Reason))"
            if (-not $best -or $gpu.VramGB -gt $best.VramGB) { $best = $gpu }
        } else {
            Write-Warn "GPU: $($gpu.Name), $(Format-GB $gpu.VramGB). Not usable: $($gpu.Reason)."
        }
    }
    if ($gpus.Count -eq 0) { Write-Info 'GPU: none detected.' }

    $backend = 'cpu'
    $vramGB = 0.0
    if ($ForceCpu) {
        Write-Info 'CPU-only mode forced with -ForceCpu.'
    } elseif ($best) {
        $backend = $best.Backend
        $vramGB = $best.VramGB
    }
    $package = $Packages[$backend]

    Show-Task 'Checking hardware' 'Disk space' 90
    if (-not $InstallDir) { $script:InstallPath = Join-Path $env:USERPROFILE 'QwenImage' } else { $script:InstallPath = $InstallDir }
    $installPath = [System.IO.Path]::GetFullPath($script:InstallPath)
    $freeGB = Get-FreeSpaceGB $installPath
    if ($null -ne $freeGB) { Write-Ok "Disk: $(Format-GB $freeGB) free at $installPath" } else { Write-Warn "Could not read free space for $installPath" }
    if ($installPath.Length -gt 60) { Write-Warn 'The install path is long. Windows path limits can break Python packages; a short path such as D:\QwenImage is safer.' }
    Clear-Task

    # Verdict
    Write-Host ''
    if ($backend -eq 'cpu') {
        Write-Warn 'Verdict: no usable GPU, so this will run on the CPU.'
        Write-Host '         It works, but a 7B image model on CPU is very slow: expect many minutes per image even'
        Write-Host '         with Turbo at 1024x1024, and far longer for edits. Fine for a look, painful for real use.'
        $verdict = 'CPU only (very slow)'
    } elseif ($vramGB -ge 20) {
        Write-Ok "Verdict: comfortable. $(Format-GB $vramGB) VRAM holds the image model with room to spare."
        $verdict = "$($best.Name), comfortable"
    } elseif ($vramGB -ge 12) {
        Write-Ok "Verdict: good. $(Format-GB $vramGB) VRAM runs it, with ComfyUI moving the encoder in and out of system RAM."
        $verdict = "$($best.Name), good"
    } else {
        Write-Warn "Verdict: it will run, slowly. $(Format-GB $vramGB) VRAM means heavy offloading to system RAM. Use Turbo and 1024x1024."
        $verdict = "$($best.Name), slow (low VRAM)"
    }
    Write-Info "ComfyUI build for this machine: $($package.Label)"
    Add-Report 'ok' "$(Format-GB $ramGB) RAM, $verdict"

    # ---- 2. Choose setup ---------------------------------------------------
    Start-Stage 2 'Choose setup'

    $recommended = 'Turbo'
    if ($vramGB -ge 16) { $recommended = 'Both' }

    Write-Host ''
    Write-Host '   #  Setup   Download   Steps   Notes'
    $options = @(
        [pscustomobject]@{ Index = 1; Name = 'Turbo'; Size = '~17 GB'; Steps = '8';      Note = 'Fast. Best pick under 16 GB VRAM or on CPU.' }
        [pscustomobject]@{ Index = 2; Name = 'Base';  Size = '~17 GB'; Steps = '25';     Note = 'Best quality, about 3x slower per image.' }
        [pscustomobject]@{ Index = 3; Name = 'Both';  Size = '~25 GB'; Steps = '8 / 25'; Note = 'Shares the encoder and VAE between them.' }
    )
    foreach ($option in $options) {
        $marker = ' '
        if ($option.Name -eq $recommended) { $marker = '*' }
        $line = ' {0} {1,-2} {2,-7} {3,-10} {4,-7} {5}' -f $marker, $option.Index, $option.Name, $option.Size, $option.Steps, $option.Note
        if ($option.Name -eq $recommended) { Write-Host $line -ForegroundColor Green } else { Write-Host $line }
    }
    Write-Host ''
    Write-Host "   * recommended for this machine: $recommended"
    Write-Host '   Every setup can both create images from text and edit existing images.'
    Write-Host '   Licence: Qwen-Image-2.1 weights are research / non-commercial use (Qwen Research License).' -ForegroundColor Yellow

    if ($CheckOnly) {
        Add-Report 'ok' "recommended $recommended (check only, nothing installed)"
        return
    }

    $choice = $recommended
    if ($Variant) {
        $choice = $Variant
    } elseif (-not $Yes) {
        Hide-Progress
        Write-Host ''
        $answer = Read-Host "  Pick 1, 2 or 3 (Enter = $recommended)"
        Show-Overall
        if (-not [string]::IsNullOrWhiteSpace($answer)) {
            $picked = $options | Where-Object { ([string]$_.Index -eq $answer.Trim()) -or ($_.Name -eq $answer.Trim()) }
            if ($picked) { $choice = $picked.Name } else { Write-Warn "Did not recognise '$answer', using $recommended." }
        }
    }

    if ($backend -eq 'cpu' -or $ramGB -lt 15) {
        if (-not (Confirm-Step 'This machine is below what the model really wants (see the verdict above). Continue anyway?' $true)) {
            throw 'Stopped at your request before downloading anything.'
        }
    }

    $files = @()
    $workflows = @()
    if ($choice -eq 'Turbo' -or $choice -eq 'Both') { $files += $FileTurbo; $workflows += $WorkflowsTurbo }
    if ($choice -eq 'Base'  -or $choice -eq 'Both') { $files += $FileBase;  $workflows += $WorkflowsBase }
    $files += $FileEncoder
    $files += $FileVae
    if ($PromptEnhancer) { $files += $FilePeT2i; $files += $FilePeI2i }

    Write-Ok "Setup: $choice"
    Add-Report 'ok' $choice

    # ---- 3. ComfyUI --------------------------------------------------------
    Start-Stage 3 'ComfyUI install'

    if (-not (Test-Path -LiteralPath $installPath)) { New-Item -ItemType Directory -Path $installPath -Force | Out-Null }
    $root = Find-ComfyRoot $installPath

    $modelsRoot = $null
    if ($root) { $modelsRoot = Join-Path $root 'ComfyUI\models' }
    $needGB = 3.0
    foreach ($file in $files) {
        $present = $false
        if ($modelsRoot) { $present = Test-Path -LiteralPath (Join-Path $modelsRoot (Join-Path $file.Folder $file.Name)) }
        if (-not $present) { $needGB += $file.SizeGB }
    }
    if (-not $root) { $needGB += 14 }    # archive plus unpacked ComfyUI, approximate
    $freeGB = Get-FreeSpaceGB $installPath
    if ($null -ne $freeGB -and $freeGB -lt $needGB) {
        throw "Need about $(Format-GB $needGB) free but only $(Format-GB $freeGB) is available at $installPath. Re-run with -InstallDir <folder on a bigger drive>."
    }
    Write-Ok "Disk space is enough (about $(Format-GB $needGB) needed, $(Format-GB $freeGB) free)"

    if ($root) {
        Write-Ok "ComfyUI already installed at $root"
        Write-Info 'If workflows report missing nodes, run update\update_comfyui_stable.bat in that folder.'
    } else {
        Install-Comfy $installPath $package
        $root = Find-ComfyRoot $installPath
        if (-not $root) { throw "ComfyUI was unpacked but ComfyUI\main.py was not found under $installPath." }
        Write-Ok "ComfyUI installed at $root"
    }

    $launcher = Find-Launcher $root $package.Launcher
    if (-not $launcher) {
        throw "Could not find $($package.Launcher) under $root. The existing ComfyUI there may be a different build than this machine needs ($($package.Label))."
    }
    Write-Ok "Launcher: $launcher"
    Add-Report 'ok' "$($package.Label) at $root"

    # ---- 4. Models ---------------------------------------------------------
    Start-Stage 4 'Model download'

    $modelsRoot = Join-Path $root 'ComfyUI\models'
    $position = 0
    $downloaded = 0
    foreach ($file in $files) {
        $position++
        $folder = Join-Path $modelsRoot $file.Folder
        if (-not (Test-Path -LiteralPath $folder)) { New-Item -ItemType Directory -Path $folder -Force | Out-Null }
        $target = Join-Path $folder $file.Name
        if (Test-Path -LiteralPath $target) {
            Write-Ok "File $position of $($files.Count): $($file.What) is already there"
            continue
        }
        Write-Info "File $position of $($files.Count): $($file.What), about $(Format-GB $file.SizeGB)"
        $url = "$ModelBaseUrl/$($file.Folder)/$($file.Name)"
        Save-FileWithProgress $url $target ("File $position of $($files.Count): $($file.What)")
        $downloaded++
    }
    Add-Report 'ok' "$($files.Count) files in place ($downloaded downloaded this run)"

    # ---- 5. Workflows ------------------------------------------------------
    Start-Stage 5 'Workflows'

    $workflowDir = Join-Path $root 'ComfyUI\user\default\workflows'
    if (-not (Test-Path -LiteralPath $workflowDir)) { New-Item -ItemType Directory -Path $workflowDir -Force | Out-Null }
    $saved = 0
    $missed = 0
    foreach ($name in $workflows) {
        $target = Join-Path $workflowDir $name
        if (Test-Path -LiteralPath $target) { Write-Ok "$name is already there"; $saved++; continue }
        try {
            Save-FileWithProgress "$WorkflowBaseUrl/$name" $target "Workflow $name"
            $saved++
        } catch {
            Write-Warn "Could not fetch ${name}: $($_.Exception.Message)"
            $missed++
        }
    }
    if ($missed -gt 0) {
        Write-Info 'Missing ones are also built in: in ComfyUI open Templates and search for "Qwen-Image-2.1".'
        Add-Report 'warn' "$saved saved, $missed not fetched (use the built-in Templates instead)"
    } else {
        Add-Report 'ok' "$saved workflows saved"
    }

    # Start menu for humans: one file to double-click next time.
    $startFile = Join-Path $installPath 'Start Qwen Image.cmd'
    try {
        $launcherDir = Split-Path -Parent $launcher
        $launcherName = Split-Path -Leaf $launcher
        $lines = @('@echo off', "cd /d `"$launcherDir`"", "call `"$launcherName`"")
        Set-Content -LiteralPath $startFile -Value $lines -Encoding ASCII
        Write-Ok "Start file written: $startFile"
    } catch {
        Write-Warn "Could not write the start file: $($_.Exception.Message)"
        $startFile = $launcher
    }

    # ---- 6. Start and test -------------------------------------------------
    Start-Stage 6 'Start and test'

    if ($NoLaunch) {
        Write-Info 'Skipped (-NoLaunch).'
        Add-Report 'skip' 'not started'
    } else {
        $stats = Get-ComfyStats
        if ($stats) {
            Write-Ok 'ComfyUI is already running.'
        } else {
            Write-Info 'Starting ComfyUI in its own window (the first start is the slowest)...'
            Start-Process -FilePath $launcher -WorkingDirectory (Split-Path -Parent $launcher) | Out-Null
            $watch = [Diagnostics.Stopwatch]::StartNew()
            $limit = 420
            while (-not $stats -and $watch.Elapsed.TotalSeconds -lt $limit) {
                Show-Task 'Starting ComfyUI' ('Waiting for it to answer on port 8188... {0} elapsed' -f (Format-Duration $watch.Elapsed.TotalSeconds)) ([int](100 * $watch.Elapsed.TotalSeconds / $limit))
                Start-Sleep -Seconds 2
                $stats = Get-ComfyStats
            }
            Clear-Task
        }

        if (-not $stats) {
            Write-Bad "ComfyUI did not answer on $ComfyApi within 7 minutes. Look at its own window for the error."
            Add-Report 'warn' 'ComfyUI did not answer; check its window'
        } else {
            $device = $null
            if ($stats.devices) { $device = @($stats.devices)[0] }
            $version = [string]$stats.system.comfyui_version
            Write-Ok "ComfyUI $version is running at $ComfyApi"
            $deviceText = 'unknown device'
            if ($device) {
                $deviceVram = [math]::Round(([double]$device.vram_total) / 1GB, 1)
                $deviceText = "$($device.type): $($device.name)"
                if ([string]$device.type -eq 'cpu') {
                    if ($backend -ne 'cpu') { Write-Warn 'ComfyUI started on the CPU even though a GPU was expected. Check the GPU driver, then restart ComfyUI.' }
                    else { Write-Info 'Device: CPU' }
                } else {
                    Write-Ok "Device: $($device.name), $(Format-GB $deviceVram) VRAM visible to ComfyUI"
                }
            }
            if (($backend -ne 'cpu') -and $device -and ([string]$device.type -eq 'cpu')) { Add-Report 'warn' "ComfyUI $version running, but on CPU" }
            else { Add-Report 'ok' "ComfyUI $version, $deviceText" }
        }
    }

    $script:Finished = [pscustomobject]@{ StartFile = $startFile; Root = $root; Choice = $choice }
}

# ----------------------------------------------------------------------------
# Entry point: log everything, show what failed, keep the window open.
# ----------------------------------------------------------------------------
$exitCode = 0
$script:InstallPath = $null

$logFolder = $PSScriptRoot
if (-not $logFolder) { $logFolder = $env:TEMP }
$script:LogPath = Join-Path $logFolder 'Install-QwenImage.log'
$transcribing = $false
try {
    Start-Transcript -Path $script:LogPath -Force | Out-Null
    $transcribing = $true
} catch {
    try {
        $script:LogPath = Join-Path $env:TEMP 'Install-QwenImage.log'
        Start-Transcript -Path $script:LogPath -Force | Out-Null
        $transcribing = $true
    } catch {
        $script:LogPath = $null
    }
}

Write-Host ''
Write-Host 'Qwen-Image local setup for Windows (create and edit images)' -ForegroundColor White
Write-Host '-----------------------------------------------------------'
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
    Write-Host '  Downloads are resumable: re-running picks up where this stopped.'
}

try { Hide-Progress } catch { }
try { Show-Report } catch { }

if ($exitCode -eq 0 -and $script:Finished) {
    Write-Host ''
    Write-Host '== Ready' -ForegroundColor Cyan
    Write-Host "  Open in your browser:  $ComfyApi"
    Write-Host "  Start it next time:    $($script:Finished.StartFile)"
    Write-Host '  Create an image:       Workflows panel (press W) > image_qwen_image_2_1_..._t2i > type a prompt > Run'
    Write-Host '  Edit an image:         Workflows panel > ..._image_edit > load your picture > describe the change > Run'
    Write-Host "  Results are saved in:  $(Join-Path $script:Finished.Root 'ComfyUI\output')"
    Write-Host '  Tips: start at 1024x1024; the first run loads about 17 GB of weights, so it is slower than later runs.'
}

if ($script:LogPath) {
    Write-Host ''
    Write-Host "Full log saved to: $($script:LogPath)"
}

if ($transcribing) { try { Stop-Transcript | Out-Null } catch { } }

if (-not $NoPause -and -not $Yes) {
    Write-Host ''
    $null = Read-Host 'Press Enter to close this window'
}
exit $exitCode
