# Offline check: the app finds the right NVIDIA GPU, picks a mode for it (CPU without one, AMD/Intel when that mode is
# on), maps default browsers, finds the open one, and picks the captions language from Windows'. Loads those functions from CaptionsApp.ps1
# with nvidia-smi, the registry and Windows' adapter list faked (nothing else runs).
# Also captions.ps1's device lookup, how it points the profile at the audio, its downloads (local files only), and when
# it stops restarting an engine that keeps crashing.
# usage: powershell -File bench/test_compat.ps1
$ast = [Management.Automation.Language.Parser]::ParseFile("$PSScriptRoot\..\CaptionsApp.ps1", [ref]$null, [ref]$null)
foreach ($name in "Get-Gpu", "Other-Gpu", "Gpu-Problem", "Have-Model", "Pick-Mode", "Check-Auto", "Whisper-Precision", "Default-Browser", "Resolve-Browser", "Caption-Language") {
    $fn = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true)
    Invoke-Expression $fn.Extent.Text
}
foreach ($s in $ast.FindAll({ param($n) $n -is [Management.Automation.Language.AssignmentStatementAst] -and
                                     "$($n.Left)" -in '$languages', '$modes', '$models', '$autoPercent', '$headroomGB', '$slowMs', '$amdIntel', '$browsers' }, $true)) {
    Set-Variable "$($s.Left)".TrimStart('$') (Invoke-Expression $s.Right.Extent.Text)
}
function Fail($what) { "FAIL: $what"; exit 1 }

# two GPUs: the bigger one, whatever order nvidia-smi lists them in
$script:smi = "NVIDIA GeForce GTX 1050, 2048, 100, 560.94, 6.1", "NVIDIA GeForce RTX 3060, 12288, 1024, 560.94, 8.6"
function nvidia-smi { $global:LASTEXITCODE = 0; $script:smi }
$g = Get-Gpu
if ($g.Name -ne "NVIDIA GeForce RTX 3060" -or $g.Total -ne 12 -or $g.Free -ne 11 -or $g.Cap -ne 8.6 -or $g.Driver -ne 560.94) { Fail "two GPUs: $($g | Out-String)" }
$script:smi = "NVIDIA GeForce RTX 4060 Laptop GPU, 8188, 400, 581.15, 8.9"
if ((Get-Gpu).Name -ne "NVIDIA GeForce RTX 4060 Laptop GPU") { Fail "one GPU" }
$script:smi = $null
if ($null -ne (Get-Gpu)) { Fail "no GPU" }
"gpu ok"

# modes: the best that fits; CPU without a usable NVIDIA GPU or when not even Mini fits
$script:ceiling = $null
$gpu8 = @{ Name = "RTX 4060"; Total = 8; Free = 7.6; Driver = 581; Cap = 8.9 }
foreach ($case in @(@("Auto", $gpu8, "Balanced"), @("100", $gpu8, "Accurate"), @("25", $gpu8, "Mini"),
                    @("Auto", @{ Name = "GTX 1650"; Total = 4; Free = 3.5; Driver = 581; Cap = 7.5 }, "Lite"),
                    @("Auto", @{ Name = "RTX 3060 Laptop"; Total = 6; Free = 5.6; Driver = 581; Cap = 8.6 }, "Fast"),
                    @("Auto", @{ Name = "RTX 4060"; Total = 8; Free = 2.1; Driver = 581; Cap = 8.9 }, "Mini"),
                    @("Auto", @{ Name = "RTX 4060"; Total = 8; Free = 1.9; Driver = 581; Cap = 8.9 }, "CPU"), @("Auto", $null, "CPU"))) {
    $got = & { function Test-Path { $true }; Pick-Mode $case[0] $case[1] }
    if ($got -ne $case[2]) { Fail "mode for $($case[0]) on $($case[1].Name): $got" }
}
# CPU mode's Whisper not downloaded, Mini's models here: Mini if it just fits (also with what our running engine holds).
# Each case: GPU use, GB free, GB our engine holds, the models here, the mode
foreach ($case in @(@("Auto", 1.9, 0, "turbo nllb", "Mini"), @("Auto", 0.2, 1.7, "turbo nllb", "Mini"), @("Auto", 1.6, 0, "turbo nllb", "CPU"),
                    @("Auto", 1.9, 0, "turbo nllb small", "CPU"), @("Auto", 1.9, 0, "nllb", "CPU"), @("Auto", 1.9, 0, "turbo", "CPU"),
                    @("20", 1.9, 0, "turbo nllb", "CPU"))) {
    $got = & { function Test-Path { $case[3] -match $(if ("$args" -like "*.cache\whisper\small-ct2-fp16\model.bin") { "small" } elseif ("$args" -like "*.cache\whisper\large-v3-turbo-ct2-fp16\model.bin") { "turbo" }
                                                      elseif ("$args" -like "*.cache\nllb200_ct2\small\model.bin") { "nllb" } else { "no such model" }) }
               Pick-Mode $case[0] @{ Name = "RTX 4060"; Total = 8; Free = $case[1]; Driver = 581; Cap = 8.9 } $case[2] }
    if ($got -ne $case[4]) { Fail "mode for $($case[0]) with $($case[1]) + $($case[2]) GB free and $($case[3]): $got" }
}
foreach ($g in $null, @{ Name = "GTX 960"; Total = 4; Free = 4; Driver = 581; Cap = 5.2 }, @{ Name = "GTX 1060"; Total = 6; Free = 6; Driver = 472; Cap = 6.1 }) {
    if ((Gpu-Problem $g) -notmatch "processor") { Fail "problem for $($g.Name): $(Gpu-Problem $g)" }
}
if (Gpu-Problem $gpu8) { Fail "problem for a good GPU" }
"modes ok"

# AMD/Intel mode, when its switch is on: the first AMD or Intel card in Windows' list, only with the Vulkan loader
# there; never an NVIDIA card or a virtual adapter; nothing (not an error) when Windows can't list them
$amdIntel = $true
$nv = [pscustomobject]@{ Name = "NVIDIA GeForce RTX 4060 Laptop GPU"; PNPDeviceID = "PCI\VEN_10DE&DEV_28A0&SUBSYS_3B5617AA&REV_A1\4&1" }
$amd = [pscustomobject]@{ Name = "AMD Radeon 780M Graphics"; PNPDeviceID = "PCI\VEN_1002&DEV_15BF&SUBSYS_3B5617AA&REV_C5\4&2" }
$intel = [pscustomobject]@{ Name = "Intel(R) Arc(TM) Graphics"; PNPDeviceID = "PCI\VEN_8086&DEV_7D55&SUBSYS_0C401028&REV_08\3&3" }
$remote = [pscustomobject]@{ Name = "Microsoft Remote Display Adapter"; PNPDeviceID = "SWD\REMOTEDISPLAYENUM\RDPIDDDRIVER" }
foreach ($case in @(@(@($amd), $true, "AMD Radeon 780M Graphics"), @(@($nv, $intel), $true, "Intel(R) Arc(TM) Graphics"),
                    @(@($intel, $amd), $true, "Intel(R) Arc(TM) Graphics"), @(@($nv, $remote), $true, $null),
                    @(@($amd), $false, $null), @("throw", $true, $null))) {
    $got = & { function Get-CimInstance { if ($case[0] -eq "throw") { throw "no WMI" } $case[0] }
               function Test-Path { $case[1] }
               try { Other-Gpu } catch { "threw" } }
    if ($got -ne $case[2]) { Fail "AMD/Intel card from $($case[0].Name -join ', ') (Vulkan $($case[1])): $got" }
}
$amdIntel = $false
if (& { function Get-CimInstance { $amd }; function Test-Path { $true }; Other-Gpu }) { Fail "AMD/Intel card with the switch off" }
# then a card NVIDIA can't use sends captions to the AMD/Intel card, and the app says so
$script:otherGpu = "AMD Radeon 780M Graphics"
foreach ($g in $null, @{ Name = "GTX 960"; Total = 4; Free = 4; Driver = 581; Cap = 5.2 }, @{ Name = "GTX 1060"; Total = 6; Free = 6; Driver = 472; Cap = 6.1 }) {
    if ((Gpu-Problem $g) -notmatch "run on the AMD Radeon 780M Graphics \(AMD/Intel mode\)") { Fail "problem for $($g.Name) beside an AMD card: $(Gpu-Problem $g)" }
}
foreach ($case in @(@("Auto", $null, "AMD/Intel"), @("Auto", $gpu8, "Balanced"), @("25", $gpu8, "Mini"))) {
    $got = & { function Test-Path { $true }; Pick-Mode $case[0] $case[1] }
    if ($got -ne $case[2]) { Fail "mode for $($case[0]) on $($case[1].Name) beside an AMD card: $got" }
}
$script:otherGpu = $null
# Auto's step-down goes one mode down: for a line slower than $slowMs not from Lite or Mini, for a full graphics card
# (three checks in a row) also from those, and never from CPU or AMD/Intel, where it would restart the same mode again
# and again. Each case: the mode, the next one when slow, the next one when full
$script:budget = "Auto"
foreach ($case in @(@("Fast", "Lite", "Lite"), @("Lite", $null, "Mini"), @("Mini", $null, "CPU"), @("CPU", $null, $null), @("AMD/Intel", $null, $null))) {
    $script:running = $case[0]; $script:restart = $false; $script:ceiling = $null; $script:full = 0
    & { function Get-Gpu { $null }; function Get-Content { "5000" }; function Stop-Captions {}; Check-Auto }
    if ($script:restart -ne [bool]$case[1] -or $script:ceiling -ne $case[1]) { Fail "Auto step-down from a slow $($case[0]): $script:restart $script:ceiling" }
    $script:restart = $false; $script:ceiling = $null; $script:full = 0
    & { function Get-Gpu { @{ Free = 0.1 } }; function Get-Content { "300" }; function Stop-Captions {}; function Test-Path { $true }; Check-Auto; Check-Auto
        if ($script:restart) { Fail "Auto step-down from $($case[0]) after two checks" }; Check-Auto }
    if ($script:restart -ne [bool]$case[2] -or $script:ceiling -ne $case[2]) { Fail "Auto step-down from $($case[0]) on a full card: $script:restart $script:ceiling" }
}
# Mini stays while CPU mode's Whisper isn't downloaded, and a check that finds room starts the count again
$script:running = "Mini"; $script:restart = $false; $script:ceiling = $null; $script:full = 0
& { function Get-Gpu { @{ Free = 0.1 } }; function Get-Content { "300" }; function Stop-Captions {}
    function Test-Path { if ("$args" -notlike "*whisper\small-ct2-fp16\model.bin") { Fail "Auto step-down looks for $args" }; $false }
    foreach ($i in 1..4) { Check-Auto } }
if ($script:restart -or $script:ceiling) { Fail "Auto step-down from Mini to a mode that isn't downloaded" }
$script:running = "Fast"; $script:full = 0
& { function Get-Gpu { @{ Free = $free } }; function Get-Content { "300" }; function Stop-Captions {}; foreach ($free in 0.1, 0.1, 0.3, 0.1) { Check-Auto } }
if ($script:restart) { Fail "Auto step-down without three full checks in a row" }
# the mode after a step-down: not above the ceiling, however much is free
foreach ($m in "Mini", "CPU") {
    $script:ceiling = $m
    $got = & { function Test-Path { $true }; Pick-Mode "Auto" $gpu8 }
    if ($got -ne $m) { Fail "mode after a step-down to ${m}: $got" }
}
$script:ceiling = $null
"AMD/Intel mode ok"

# Whisper's precision: float16 math only where CTranslate2 runs it (7.0+); int8 on the processor, a GTX 10 and a
# driver too old to report the compute capability (CTranslate2 would refuse float16 there, not fall back)
foreach ($case in @(@("Balanced", $gpu8, "int8_float16"), @("Lite", @{ Cap = 7.5 }, "int8_float16"), @("Lite", @{ Cap = 7.0 }, "int8_float16"),
                    @("Lite", @{ Cap = 6.1 }, "int8"), @("Lite", @{ Cap = $null }, "int8"), @("Mini", $gpu8, "int8_float16"), @("CPU", $gpu8, "int8"), @("CPU", $null, "int8"))) {
    $got = Whisper-Precision $case[0] $case[1]
    if ($got -ne $case[2]) { Fail "precision for $($case[0]) at $($case[1].Cap): $got" }
}
"precision ok"

$script:progId = $null
function Get-ItemProperty { [pscustomobject]@{ ProgId = $script:progId } }
foreach ($case in @(@($null, "msedge"), @("MSEdgeHTM", "msedge"), @("ChromeHTML", "chrome"), @("FirefoxURL-308046B0AF4A39CB", "firefox"),
                    @("BraveHTML", "brave"), @("OperaStable", "opera"), @("Opera GXStable", "opera"), @("VivaldiHTM.ABC", "vivaldi"),
                    @("SomeOtherBrowserURL", "system"))) {
    $script:progId = $case[0]
    if ((Default-Browser) -ne $case[1]) { Fail "browser $($case[0]): $(Default-Browser)" }
}
# Auto listens to the one browser that is open. Edge's background processes have no window; of an open browser's
# processes, one has
function Get-Process($Name, $ErrorAction) { foreach ($h in $script:windows[$Name]) { [pscustomobject]@{ MainWindowHandle = [IntPtr]$h } } }
$script:progId, $script:browser = "FirefoxURL-1", "auto"
foreach ($case in @(@{ chrome = 0, 7, 0; msedge = 0, 0 }, "chrome"), @(@{ chrome = 0, 7; msedge = 8 }, "firefox"),
                  @(@{ msedge = 0, 0 }, "firefox"), @(@{}, "firefox"), @(@{ msedge = 8 }, "msedge")) {
    $script:windows = $case[0]
    if ((Resolve-Browser) -ne $case[1]) { Fail "open browser: $(Resolve-Browser), not $($case[1])" }
}
Remove-Item Function:\Get-Process
"browsers ok"

$script:captionLang = "Auto"
foreach ($case in @(@("zh-TW", "Chinese (Traditional)"), @("zh-HK", "Chinese (Traditional)"), @("zh-CN", "Chinese"),
                    @("vi-VN", "Vietnamese"), @("nl-NL", "Dutch"), @("ja-JP", "Japanese"), @("sv-SE", "Swedish"),
                    @("nb-NO", "Norwegian"), @("fil-PH", "Tagalog"), @("he-IL", "Hebrew"), @("el-GR", "English"))) {
    $got = & { [Threading.Thread]::CurrentThread.CurrentUICulture = $case[0]; Caption-Language }
    if ($got -ne $case[1]) { Fail "captions language for $($case[0]): $got" }
}
"languages ok"

# captions.ps1's lookup of the default speakers (0) and microphone (1) compiles, and answers a name or null, never
# throws: CI has no audio devices, a PC has both
$cap = [Management.Automation.Language.Parser]::ParseFile("$PSScriptRoot\..\app\captions.ps1", [ref]$null, [ref]$null)
$add = $cap.FindAll({ param($n) $n -is [Management.Automation.Language.CommandAst] -and "$($n.GetCommandName())" -eq "Add-Type" }, $true) |
    Where-Object { "$_" -like "*-Name Speakers*" }
Invoke-Expression $add.Extent.Text
foreach ($flow in 0, 1) {
    $n = [W.Speakers]::Name($flow); $r = [W.Speakers]::Rate($flow)
    if (($null -ne $n -and $n -isnot [string]) -or $r -lt 0) { Fail "device $flow`: $n @ $r" }
}
"devices ok"

# captions.ps1 points the profile at the audio: only those four lines change, and a device name stays one quoted value
$fn = $cap.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Write-Profile" }, $true)
Invoke-Expression $fn.Extent.Text
$yaml = Join-Path ([IO.Path]::GetTempPath()) "test_compat_profile.yaml"
$before = "audio_api: WASAPI", "audio_input_device: ''", "audio_input_process: brave.exe", "phrase_time_limit: 30",
          "plugin_settings:", "  audio_input_device: keep", "whisper_cpu_threads: 0"
[IO.File]::WriteAllLines($yaml, [string[]]$before)
Write-Profile $yaml "" "Bob's Mic: USB [Loopback]" 10 8
$after = [IO.File]::ReadAllLines($yaml)
$want = "audio_api: WASAPI", "audio_input_device: 'Bob''s Mic: USB [Loopback]'", "audio_input_process: ''", "phrase_time_limit: 10",
        "plugin_settings:", "  audio_input_device: keep", "whisper_cpu_threads: 8"
if (($after -join "`n") -cne ($want -join "`n")) { Fail "profile for a device:`n$($after -join "`n")" }
Write-Profile $yaml "vrchat.exe" "" 30 0
$after = [IO.File]::ReadAllLines($yaml)
if ($after[1] -cne "audio_input_device: ''" -or $after[2] -cne "audio_input_process: 'vrchat.exe'" -or $after[3] -cne "phrase_time_limit: 30") {
    Fail "profile for an app:`n$($after -join "`n")"
}
Remove-Item -LiteralPath $yaml
"profile ok"

# captions.ps1 waits, and the app says why, when Windows' privacy switches keep desktop apps off the microphone (the
# engine crashed at each start): the PC's switch or the desktop apps' one set to Deny blocks it; the Store apps' one
# (HKCU's own Value) doesn't, nor do missing keys
# another signed-in Windows user's browser isn't the one to wait for
$fn = $cap.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "App-Open" }, $true)
if (-not $fn) { Fail "no App-Open" }
& {
    Invoke-Expression $fn.Extent.Text
    function Get-Process { New-Object psobject -Property @{ SessionId = 7 } }
    $App, $session = "brave", 7
    if (-not (App-Open)) { Fail "this user's open browser isn't seen" }
    $session = 8
    if (App-Open) { Fail "another Windows user's browser counts as open" }
}
$fn = $cap.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Mic-Blocked" }, $true)
Invoke-Expression $fn.Extent.Text
function Get-ItemProperty($LiteralPath) {
    if ($script:deny -eq "missing") { $null } elseif ($script:deny -and $LiteralPath -like $script:deny) { [pscustomobject]@{ Value = "Deny" } } else { [pscustomobject]@{ Value = "Allow" } }
}
foreach ($case in @($null, $false), @("missing", $false), @("HKLM:*microphone", $true), @("HKCU:*microphone", $false), @("*\NonPackaged", $true)) {
    $script:deny = $case[0]
    if ((Mic-Blocked) -ne $case[1]) { Fail "microphone blocked by $($case[0]): $(Mic-Blocked)" }
}
"microphone switches ok"

# captions.ps1's download list for each mode's profile: every entry pinned (size and SHA-256), none missing; AMD/Intel
# mode also gets Whisper small, which the engine runs if the GPU program fails, and the CPU cores for it
foreach ($s in $cap.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.AssignmentStatementAst] -and
                                                         "$($_.Left)" -match '^\$(mirrors|vad|whisper\w*|translator(\.\w+)?|runner)$' }) {
    Invoke-Expression $s.Extent.Text
}
$speechSwitch = $cap.EndBlock.Statements | Where-Object { "$($_.Left)" -eq '$speech' }
$list = ($cap.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.ForEachStatementAst] -and "$($_.Variable)" -eq '$m' }).Condition
$threads = $cap.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.IfStatementAst] -and "$($_.Clauses[0].Item1)" -like '*$profileName -in*' }
foreach ($p in Get-ChildItem -LiteralPath "$PSScriptRoot\..\app\Profiles" -Filter *.yaml) {
    $profileName = $p.BaseName
    $speech = Invoke-Expression $speechSwitch.Right.Extent.Text
    $get = @(Invoke-Expression $list.Extent.Text)
    foreach ($m in $get) {
        if (-not $m -or -not $m.Label -or $m.Size -le 0 -or $m.Sha -notmatch '^[0-9A-F]{64}$' -or -not ($m.File -or $m.Url) -or -not $m.Done) { Fail "$($p.Name) downloads: $($m | Out-String)" }
    }
    $want = switch ($profileName) {
        "accurate" { "voice detector", "speech recognition", "translator (MiLMMT-4B)" }
        "balanced" { "voice detector", "speech recognition", "translator (MiLMMT-1B)" }
        "cpu" { "voice detector", "speech recognition (small)", "translator (NLLB-600M)" }
        "vulkan" { "voice detector", "speech recognition (small)", "GPU speech recognition program", "speech recognition (GPU)", "translator (NLLB-600M)" }
        default { "voice detector", "speech recognition", "translator (NLLB-600M)" }
    }
    if (($get.Label -join "|") -cne ($want -join "|")) { Fail "$($p.Name) downloads: $($get.Label -join ', ')" }
    $cpuThreads = 0
    $cpuThreads = & { function Get-CimInstance { [pscustomobject]@{ NumberOfCores = 6 } }; Invoke-Expression $threads.Extent.Text; $cpuThreads }
    if ($cpuThreads -ne $(if ($profileName -in "cpu", "vulkan") { 6 } else { 0 })) { Fail "$($p.Name) Whisper CPU threads: $cpuThreads" }
}
# Mini: Whisper on the graphics card, the translator on the processor (without that line it needs Lite's memory)
$mini = [IO.File]::ReadAllText("$PSScriptRoot\..\app\Profiles\mini.yaml")
if ($mini -notmatch '(?m)^ai_device: cuda\r?$' -or $mini -notmatch 'plugin_translation_fast_device:\s+type: select\s+value: cpu\s') { Fail "Mini's devices" }
# the problem report's mode list takes every mode the app can fill in
$form = [IO.File]::ReadAllText("$PSScriptRoot\..\.github\ISSUE_TEMPLATE\bug_report.yml")
foreach ($m in $modes.Keys) { if ($m -ne "AMD/Intel" -and $form -notmatch "options: \[Auto,.* $m,") { Fail "$m isn't in the problem report's mode list" } }
"download lists ok"

# captions.ps1's downloads, from local files: a pinned single file is put in place only once its size and SHA-256
# match (a wrong one is removed, a cut-off one kept to resume, one that could not be moved kept, an old one of another
# size replaced unless held open, a program also when only its bytes differ); a mirror's zip comes from the next
# mirror when one lacks it, and is unpacked
$fn = $cap.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Get-Model" }, $true)
Invoke-Expression $fn.Extent.Text
. "$PSScriptRoot\..\app\download.ps1"
function Save-Log {}
function Write-Host {}
$work = Join-Path ([IO.Path]::GetTempPath()) "test_compat_download"
$profiles = @(Get-ChildItem -LiteralPath "$PSScriptRoot\..\app\Profiles" -Filter *.yaml)
Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
$null = New-Item -ItemType Directory "$work\app", "$work\src\z", "$work\pack\inner"
[IO.File]::WriteAllBytes("$work\src\a.bin", [byte[]](0..255 + 0..255))
[IO.File]::WriteAllBytes("$work\pack\inner\model.bin", [byte[]](255..0))
& "$env:SystemRoot\System32\tar.exe" -a -cf "$work\src\z\model.zip" -C "$work\pack" inner
$url = ([Uri]"$work\src\a.bin").AbsoluteUri
$sha = (Get-FileHash -LiteralPath "$work\src\a.bin").Hash
$mirrors = ([Uri]"$work\missing\").AbsoluteUri, ([Uri]"$work\src\").AbsoluteUri  # local only, whatever path a change takes
Push-Location -LiteralPath "$work\app"
foreach ($case in @(@("good", 512, $sha, $null, "good\a.bin", $false), @("wrong", 512, ("0" * 64), "Download failed", $null, $false),
                    @("cut", 600, $sha, "Download failed", $null, $true), @("stuck", 512, $sha, "Download failed", $null, $true),
                    @("old", 512, $sha, $null, "old\a.bin", $false))) {
    $done = if ($case[0] -eq "stuck") { "stuck\gone\a.bin" } else { "$($case[0])\a.bin" }  # a folder that isn't there: the move fails
    if ($case[0] -eq "old") { $null = New-Item -ItemType Directory .cache\old -Force; [IO.File]::WriteAllBytes("$work\app\.cache\old\a.bin", [byte[]](1..100)) }  # an old build
    $got = Get-Model @{ Label = "test file"; Url = $url; Size = $case[1]; Into = $case[0]; Sha = $case[2]; Done = $done } 2>$null
    $part = ".cache\$($case[0])\a.bin.part"
    if ($got -ne $case[3] -or (Test-Path -LiteralPath ".cache\$done") -ne [bool]$case[4] -or (Test-Path -LiteralPath $part) -ne $case[5] -or (Test-Path -LiteralPath ".captions-download")) {
        Fail "download $($case[0]): $got, $(Get-ChildItem -LiteralPath .cache -Recurse -Name)"
    }
    if ($case[4] -and (Get-FileHash -LiteralPath ".cache\$done").Hash -ne $sha) { Fail "download $($case[0]): wrong file" }
}
# an old build held open (its program still running) can't be replaced: the new one is kept for the next Start
$null = New-Item -ItemType Directory .cache\held -Force
[IO.File]::WriteAllBytes("$work\app\.cache\held\a.bin", [byte[]](1..100))
$lock = [IO.File]::Open("$work\app\.cache\held\a.bin", "Open", "Read", "None")
$got = Get-Model @{ Label = "test file"; Url = $url; Size = 512; Into = "held"; Sha = $sha; Done = "held\a.bin" } 2>$null
$lock.Close()
if ($got -ne "Download failed" -or -not (Test-Path -LiteralPath ".cache\held\a.bin.part")) {
    Fail "download over a held old build: $got, $(Get-ChildItem -LiteralPath .cache -Recurse -Name)"
}
# a program of the pinned size but with other bytes (another build, or a damaged one) is replaced; then, with the pinned
# one in place, nothing is fetched (the second address has no file)
$null = New-Item -ItemType Directory .cache\exe -Force
[IO.File]::WriteAllBytes("$work\app\.cache\exe\a.exe", [byte[]](255..0 + 255..0))
foreach ($from in $url, ([Uri]"$work\missing\a.bin").AbsoluteUri) {
    $got = Get-Model @{ Label = "test program"; Url = $from; Size = 512; Into = "exe"; Sha = $sha; Done = "exe\a.exe" } 2>$null
    if ($got -or (Get-FileHash -LiteralPath ".cache\exe\a.exe").Hash -ne $sha) { Fail "program of the same size, from ${from}: $got" }
}
# a model goes by its size alone (hashing 0.9 GB at every Start takes seconds): one of the pinned size is not fetched again
[IO.File]::WriteAllBytes("$work\app\.cache\exe\a.bin", [byte[]](255..0 + 255..0))
$got = Get-Model @{ Label = "test model"; Url = ([Uri]"$work\missing\a.bin").AbsoluteUri; Size = 512; Into = "exe"; Sha = $sha; Done = "exe\a.bin" } 2>$null
if ($got) { Fail "a model of the pinned size fetched again: $got" }
$zip = Get-Item -LiteralPath "$work\src\z\model.zip"
$got = Get-Model @{ Label = "test zip"; File = "z/model.zip"; Size = $zip.Length; Into = "zip"; Sha = (Get-FileHash -LiteralPath $zip.FullName).Hash; Done = "zip\inner\model.bin" } 2>$null
if ($got -or -not (Test-Path -LiteralPath ".cache\zip\inner\model.bin") -or (Test-Path -LiteralPath ".cache\zip\model.zip")) {
    Fail "download from the second mirror: $got, $(Get-ChildItem -LiteralPath .cache -Recurse -Name)"
}
# a model that needs more room to convert than to download (Peak) says so before it downloads
function Write-Host($line) { $script:line = $line }
$m = @{ Label = "test zip"; File = "z/model.zip"; Size = $zip.Length; Into = "room"; Sha = (Get-FileHash -LiteralPath $zip.FullName).Hash; Done = "ct2\room\model.bin"; Raw = "room\inner\model.bin"; Peak = 1PB }
$got = Get-Model $m 2>$null
if ($got -ne "Not enough disk space" -or (Test-Path ".cache\room\*")) { Fail "download without room for what follows: $got, $(Get-ChildItem -LiteralPath .cache -Recurse -Name)" }
$m.Peak = 1
$null = New-Item -ItemType Directory .cache\room\.unpack\half  # by a Stop: it took room that is needed
$got = Get-Model $m 2>$null
if ($got -or -not (Test-Path -LiteralPath ".cache\room\inner\model.bin")) { Fail "download with room for what follows: $got" }
# ...and at each later Start until it is converted, less the bytes that are there (256 here: a GB less to ask for)
$m.File = "z/none.zip"
$got = Get-Model $m 2>$null
if ($got) { Fail "download of a model that only has to be converted: $got" }
$m.Peak = 1PB + 100
$null = New-Item -ItemType Directory .cache\room\.unpack\half
$got = Get-Model $m 2>$null
if ($got -ne "Not enough disk space" -or $script:line -notlike "*needs about $(1PB / 1GB + 1) GB free*") { Fail "no room to convert a downloaded model: $got, $script:line" }
if (Test-Path -LiteralPath .cache\room\.unpack) { Fail "an unpack cut short keeps its room" }
$null = New-Item -ItemType File ".cache\ct2\room\model.bin" -Force
$got = Get-Model $m 2>$null
if ($got) { Fail "a converted model: $got" }
function Write-Host {}
# MiLMMT-4B: its files, the text-only copy the plugin converts, and the result are on the disk at once (bytes of the
# weights: total_size in its model.safetensors.index.json, the text model's 3,880,263,168 parameters at 2 bytes, model.bin)
if ($translator.balanced.Peak -lt 1999811208 + 1999809338) { Fail "room for Balanced's translator: $($translator.balanced.Peak)" }  # the 1B: no copy
foreach ($m in "balanced", "accurate") {  # downloaded but not converted yet (or converted, the original deleted): no second download
    if (@($translator[$m].Done).Count -ne 1 -or $translator[$m].Done -notlike "milmmt_ct2\*" -or $translator[$m].Raw -notlike "milmmt\*") { Fail "$m's translator: what counts as downloaded" }
}
if ($translator.accurate.Peak -lt 8600158944 + 7760526336 + 3885777922) { Fail "room for Accurate's translator: $($translator.accurate.Peak)" }
"downloads ok"

# captions.ps1's restart loop: three runs in a row that ended before the engine said it was ready, however long it
# loaded, or within a minute after, stop it with a reason; a run that lasted longer starts the count again. The real loop
# and Save-Log run; the engine, the clock and the console (its last 1000 rows, as in captions.ps1) are faked. Each run:
# its seconds until the loop looks at the console, whether it is ready by then, its seconds after that, and the rows it
# prints in them
Add-Type -Name Con -Namespace W -MemberDefinition @'
public static string Out;
public static string Text() {
    var r = Out.Split('\n'); int n = System.Math.Min(1000, r.Length);
    return string.Join("\n", r, r.Length - n, n);
}
'@
$loop = $cap.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.WhileStatementAst] -and "$($_.Condition)" -eq '-not $downloadFailed' }
# a drive only PowerShell knows: like a network folder, its .Path is no file name for .NET
$null = New-PSDrive -Name wtprofiles -PSProvider FileSystem -Root $profiles[0].DirectoryName
$slow, $ready, $brief, $long = @(61, $false, 61, 0), @(61, $true, 61, 0), @(61, $true, 3, 0), @(61, $true, 61, 996)
foreach ($case in @(@("never ready", @($slow, $slow, $slow, $slow), 3), @("ready each time", @($ready, $ready, $ready, $ready), 0),
                    @("ready, but brief", @($brief, $brief, $brief, $brief), 3), @("ready in between", @($slow, $slow, $ready, $slow, $slow), 0),
                    # the last run's ready line, still in the console, isn't this run's; one that scrolls away just as this
                    # run's comes in (996 rows, and the 4 around them) doesn't hide it
                    @("ready only at first", @($ready, $slow, $slow, $slow, $slow), 4), @("ready, with a long log", @($long, $long, $long, $long), 0))) {
    $script:runs = $case[1]; $script:n = 0; $script:clock = [datetime]"2026-01-01"
    $script:logText = $script:readyAt = $null; [W.Con]::Out = "Loading..."
    Remove-Item -LiteralPath ".captions-failed" -ErrorAction SilentlyContinue
    $end = & {
        foreach ($name in "Hide-Said", "Save-Log") {
            Invoke-Expression $cap.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true).Extent.Text
        }
        function Get-Date { $script:clock }
        function Start-Sleep {}
        function Get-Process { $true }
        function Write-Profile($path) { if (-not [IO.File]::Exists($path)) { throw "the profile's path isn't one .NET can write to: $path" } }
        function Write-Host($line) { [W.Con]::Out += "`r`n$line" }
        function Start-Process {
            if ($script:n -ge $script:runs.Count) { throw "no more runs" }
            # .captions-ready, -stats, -fallback, -preparing: what the window says of this run
            if (@(Test-Path -LiteralPath ".captions-ready", ".captions-stats", ".captions-fallback", ".captions-preparing") -contains $true) { throw "the last run's files are left" }
            $script:run = $script:runs[$script:n++]; $script:looked = $false
            [W.Con]::Out += "`r`nLoading..."
            [pscustomobject]@{ Handle = 1; ExitCode = 1 } | Add-Member ScriptMethod WaitForExit {
                if ($script:looked) {
                    if ((Test-Path -LiteralPath ".captions-ready") -ne $script:run[1]) { throw ".captions-ready isn't there when the engine is ready, or is when it isn't" }
                    Set-Content -LiteralPath ".captions-stats", ".captions-fallback", ".captions-preparing" -Value "300"  # as a run leaves them
                }
                $script:clock = $script:clock.AddSeconds($script:run[2 * $script:looked])
                [W.Con]::Out += if ($script:looked) { "`r`nTranscribe: ..." * $script:run[3] } elseif ($script:run[1]) { "`r`nWhispering Tiger is now ready!" }
                $script:looked; $script:looked = $true
            } -PassThru
        }
        $top, $App, $ProfilePath, $noise = "$work\app", "brave", "wtprofiles:\$($profiles[0].Name)", "^no such line$"
        $downloadFailed, $quickCrashes = $false, 0
        try { Invoke-Expression $loop.Extent.Text; "stopped" } catch { "$_" }
    }
    $failed = "$(Get-Content -LiteralPath .captions-failed -ErrorAction SilentlyContinue)"
    $want = if ($case[2]) { "stopped", $case[2], "The engine keeps crashing" } else { "no more runs", $script:runs.Count, "" }
    if ("$end|$script:n|$failed" -ne ($want -join "|")) { Fail "engine that crashes, $($case[0]): $end after $script:n runs, '$failed'" }
}
& {
    Invoke-Expression $cap.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Hide-Said" }, $true).Extent.Text
    Invoke-Expression $cap.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Save-Log" }, $true).Extent.Text
    $top, $noise = "$work\app", "^no such line$"
    # Accurate or Balanced on the basic translator, by the words the plugin prints: noticed for this run, not the last one's
    foreach ($case in @("MiLMMT-4B translator unavailable`r`nThe caption engine stopped (exit code 1). Restarting...`r`nLoading...", $false),
                      @("SubtitleDisplayPlugin: MiLMMT-4B translator unavailable", $true), @("SubtitleDisplayPlugin: MiLMMT translator unavailable", $true)) {
        Remove-Item -LiteralPath ".captions-fallback" -ErrorAction SilentlyContinue
        $script:logText = $null; [W.Con]::Out = $case[0]
        Save-Log
        if ((Test-Path -LiteralPath ".captions-fallback") -ne $case[1]) { Fail "basic translator noticed: $(-not $case[1]) in '$($case[0])'" }
    }
    # the first start: the engine says it is ready while the plugin still prepares the translator (its file is there)
    Remove-Item -LiteralPath ".captions-ready" -ErrorAction SilentlyContinue
    Set-Content -LiteralPath ".captions-preparing" -Value ""
    $script:logText = $script:readyAt = $null; [W.Con]::Out = "Whispering Tiger is now ready!"
    Save-Log
    if ((Test-Path -LiteralPath ".captions-ready") -or $script:readyAt) { Fail "ready while the translator is still being prepared" }
    Remove-Item -LiteralPath ".captions-preparing"
    [W.Con]::Out += "`r`nSubtitleDisplayPlugin: live-line translator (MiLMMT) ready (90 s)"
    Save-Log
    if (-not (Test-Path -LiteralPath ".captions-ready")) { Fail "not ready once the translator is prepared" }
}
Remove-Item -LiteralPath ".captions-ready", ".captions-stats", ".captions-fallback", ".captions-preparing" -ErrorAction SilentlyContinue
"restarts ok"

# not installed: a folder without the engine's program (antivirus) is said to be that, not a first install
$status = $ast.Find({ param($n) $n -is [Management.Automation.Language.AssignmentStatementAst] -and "$($n.Left)" -eq '$state, $title, $text' }, $true)
$installing, $installed, $zip, $script:installer = $false, $false, $null, $null
foreach ($want in "Not installed yet", "The engine's program is gone") {
    . ([scriptblock]::Create($status.Extent.Text))
    if ($title -ne $want) { Fail "status without the engine: $title, not $want" }
    $null = New-Item -ItemType Directory audioWhisper -Force
}
$status = [scriptblock]::Create($status.Extent.Text)
$zip, $gb, $again = "a zip", 4.8, "Resume"
. $status
if ($title -ne "Download paused") { Fail "status of a paused download: $title" }
Set-Content -LiteralPath .install-error.txt -Value "Antivirus took it."  # by an install the window was closed after
. $status
if ("$title. $text" -notlike "Install failed. Antivirus took it.*Press Resume to retry.") { Fail "status of a failed install, after the window is opened again: $title. $text" }
$updating, $script:updateApply = $true, $true  # Start is off meanwhile
. $status
if ($title -ne "Updating") { Fail "status while an update installs: $title" }
$updating, $script:updateApply = $false, $false
$installed, $open, $engine, $script:running, $script:note = $true, $true, $true, "Balanced", ""
Set-Content -LiteralPath .captions-preparing -Value ""
. $status
if ("$title. $text" -ne "Starting. Preparing the translator: a few minutes, first start only.") { Fail "status while the translator is prepared: $title. $text" }
Remove-Item -LiteralPath .captions-preparing
. $status
if ("$title. $text" -notlike "Starting. Loading models: *") { Fail "status while the engine loads: $title. $text" }
Set-Content -LiteralPath .captions-stats -Value "300"
. $status
if ("$title. $text".Trim() -ne "On: Balanced. Captions appear over the video.") { Fail "status with captions on: $title. $text" }
Set-Content -LiteralPath .captions-fallback -Value ""
. $status
if ($text -notlike "*Balanced's own translator didn't load*") { Fail "status with captions on the basic translator: $title. $text" }

# Install pressed while the captions' console is still open (the engine's program went as they started): it closes, else
# captions couldn't start once the engine is back
$press = $ast.Find({ param($n) $n -is [Management.Automation.Language.InvokeMemberExpressionAst] -and "$($n.Expression)" -eq '$button' -and "$($n.Member)" -eq "Add_Click" }, $true).Arguments[0].ScriptBlock.GetScriptBlock()
function Engine-Installed { $false }
function Ours-Open { $true }
function Stop-Captions { $script:did += "stop " }
function Start-Install { $script:did += "install" }
$script:did = ""
& $press
if ($script:did -ne "stop install") { Fail "Install pressed under an open console did: $script:did" }

# after Stop the engine waits paused, and closes after a minute or for an update that is about to install; never while it
# still loads or prepares its translator (that would start over). Without an engine (captions wait for the browser)
# nothing is lost. The tick's own lines
$tick = $ast.Find({ param($n) $n -is [Management.Automation.Language.AssignmentStatementAst] -and "$($n.Left)" -eq '$tick' }, $true)
$lines = @(foreach ($start in '$starting = ', 'if ($paused -and $starting)', 'if ($paused -and -not $s') {
    $tick.Find({ param($n) $n -is [Management.Automation.Language.StatementAst] -and $n.Extent.Text.StartsWith($start) }, $true).Extent.Text })
if (@($lines -ne $null).Count -ne 3) { Fail "CaptionsApp.ps1 changed, update this test: the tick's lines that close a paused engine" }
$lines = [scriptblock]::Create($lines -join "`n")
function Stop-Captions { $script:did = "closes" }
# its name; the engine runs, it is ready, an update waits, minutes since Stop, already closing; what happens
foreach ($case in @("loading, with an update", $true, $false, $true, 0, $null, ""), @("loading, for long", $true, $false, $false, 5, $null, ""),
                  @("ready, with an update", $true, $true, $true, 0, $null, "closes"), @("ready, just stopped", $true, $true, $false, 0, $null, ""),
                  @("ready, for long", $true, $true, $false, 5, $null, "closes"), @("ready, closing already", $true, $true, $true, 5, "sent", ""),
                  @("no engine, with an update", $false, $false, $true, 0, $null, "closes"), @("no engine, for long", $false, $false, $false, 5, $null, "closes")) {
    $name, $engine, $isReady, $wantUpdate, $minutes, $script:stopping, $want = $case
    if ($isReady) { Set-Content -LiteralPath .captions-ready -Value "" } else { Remove-Item -LiteralPath .captions-ready -ErrorAction SilentlyContinue }
    $paused, $script:did, $script:pausedAt = $true, "", [DateTime]::Now.AddMinutes(-$minutes)
    . $lines
    if ($script:did -ne $want) { Fail "paused engine, ${name}: '$script:did', not '$want'" }
    if ($engine -and -not $isReady -and ([DateTime]::Now - $script:pausedAt).TotalSeconds -gt 30) { Fail "paused engine, ${name}: its minute began while it loaded" }
}
Remove-Item -LiteralPath .captions-ready -ErrorAction SilentlyContinue

# what the window does with an install that ends, or whose program comes back by itself (allowed in the antivirus): the
# tick's own lines, on files in this folder. Captions start once, never after the user's Stop, and the download isn't left
$lines = @(foreach ($start in '$installing = ', '$loading = ', 'if ($script:installer -and (Engine-Installed)', '$installed = ', '$zip = Get-Item ', 'if ($zip -and ') {
    $tick.Find({ param($n) $n -is [Management.Automation.Language.StatementAst] -and $n.Extent.Text.StartsWith($start) }, $true).Extent.Text })
if (@($lines -ne $null).Count -ne 6) { Fail "CaptionsApp.ps1 changed, update this test: the tick's install lines" }
$lines = [scriptblock]::Create($lines -join "`n")
Invoke-Expression $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Engine-Installed" }, $true).Extent.Text
function Stop-Install { $script:did += "stop "; $script:installer = $null }
function Start-Best { $script:did += "start" }
function Ours-Open { $true }
# its name; the program is there, the install still runs, its download is there, the step it is at, captions are open,
# the engine is ready; what the app does, and whether the download stays
foreach ($case in @("paused", $false, $null, $true, "", $false, $false, "", $true), @("downloading", $false, $true, $true, "", $false, $false, "", $true),
                  @("unpacked, cleaning up", $true, $true, $true, "unpack", $false, $false, "", $true), @("cleaning up under captions", $true, $true, $true, "unpack", $true, $true, "", $true),
                  @("cleaning up its folder", $true, $true, $false, "", $false, $false, "", $false), @("done", $true, $false, $false, "", $false, $false, "start", $false),
                  @("done, with captions open", $true, $false, $false, "", $true, $true, "", $false), @("back while it downloads", $true, $true, $true, "", $false, $false, "stop start", $true),
                  @("back before a byte came", $true, $true, $false, "", $false, $false, "stop start", $false),
                  @("back, its .exe alone", "alone", $true, $true, "", $false, $false, "", $true), @("back, captions started by hand", $true, $true, $true, "", $true, $true, "stop ", $false),
                  @("back, its captions loading", $true, $null, $true, "", $true, $false, "", $true), @("back, its captions on", $true, $null, $true, "", $true, $true, "", $false),
                  @("gone again under captions", "gone", $null, $true, "", $true, $true, "", $true), @("back after a pause, ready once", $true, $null, $true, "", $false, $true, "", $true)) {
    $name, $there, $runs, $zipThere, $at, $isOpen, $ready, $want, $stays = $case
    Remove-Item -LiteralPath audioWhisper, engine-download.zip, .install, .install-step, .install-error.txt, .captions-ready -Recurse -Force -ErrorAction SilentlyContinue
    if ($there -and "alone" -ne $there) { $null = New-Item -ItemType Directory audioWhisper\_internal }  # its libraries
    if ($there -and "gone" -ne $there) { $null = New-Item -ItemType File audioWhisper\audioWhisper.exe -Force }
    if ($zipThere) { Set-Content -LiteralPath engine-download.zip, .install-error.txt -Value "x" }
    if ($at) { Set-Content -LiteralPath .install-step -Value $at }
    if ($name -like "*cleaning up*") { $null = New-Item -ItemType Directory .install }
    if ($ready) { Set-Content -LiteralPath .captions-ready -Value "" }
    $script:installer = if ($null -ne $runs) { [pscustomobject]@{ HasExited = -not $runs } }
    $script:did = ""
    $open, $engine = $isOpen, $isOpen
    . $lines
    if ($script:did -ne $want) { Fail "install ${name}: the app did '$script:did', not '$want'" }
    if ((Test-Path -LiteralPath engine-download.zip) -ne $stays) { Fail "install ${name}: the download stays: $(-not $stays)" }
    if ($zipThere -and (Test-Path -LiteralPath .install-error.txt) -ne $stays) { Fail "install ${name}: the old install's error stays: $(-not $stays)" }
    if (-not $isOpen) { continue }
    $open, $engine = $false, $false  # Stop: the engine closes a minute later
    . $lines
    if ($script:did -ne $want) { Fail "install ${name}: captions start again after Stop" }
}
"status ok"

# a download outlasts a dropped connection: a stand-in for curl plays each run as "exit code:bytes" (the last one again
# and again), a stand-in for the waits adds them up
function Start-Sleep($Seconds) { $script:slept += $Seconds }
function Start-Process($FilePath, [switch]$NoNewWindow, [switch]$PassThru, $ArgumentList) {
    $code, $bytes = $script:plan[[Math]::Min($script:runs, $script:plan.Count - 1)].Split(":")
    $script:runs++
    $script:asked += [regex]::Match($ArgumentList, 'https://(\w)[^"]*"$').Groups[1].Value
    $script:line = $ArgumentList
    [IO.File]::AppendAllText("$work\app\part", "x" * $bytes)
    New-Object psobject -Property @{ ExitCode = [int]$code; Handle = 0 } | Add-Member ScriptMethod WaitForExit { $true } -PassThru
}
$off = @("6:0") * 14  # 7 rounds of both mirrors without a connection
foreach ($case in @(@("a drop, then 2 rounds offline", @("56:4", "56:0", "6:0", "6:0", "6:0", "0:6"), "aababa", 35, 10),
                    @("no connection at all", @("7:0"), ("ab" * 8), 280, 0), @("no such file", @("22:0"), "ab", 0, 0),
                    @("a full disk", @("23:0", "6:0"), "ab", 0, 0), @("a mirror that keeps dropping", (@("56:1") * 5 + "0:5"), "aaaaab", 25, 10),
                    @("data starts the wait again", ($off + "56:4" + $off + "0:6"), (("ab" * 7) + "a" + ("ab" * 7) + "a"), 565, 10))) {
    [IO.File]::WriteAllText("$work\app\part", "")
    $script:plan, $script:runs, $script:asked, $script:slept = $case[1], 0, "", 0
    Save-File "https://a.example/f", "https://b.example/f" "$work\app\part" 10
    $got = "$script:asked $script:slept s $((Get-Item -LiteralPath "$work\app\part").Length) bytes"
    if ($got -cne "$($case[2]) $($case[3]) s $($case[4]) bytes") { Fail "download, $($case[0]): $got" }
}
$script:plan, $script:runs, $script:asked = @("6:0"), 0, ""
[IO.File]::WriteAllText("$work\app\part", "")
Save-File "https://a.example/f", "https://b.example/f" "$work\app\part" 10 { param($codes) "$codes" -eq "6 6" }
if ($script:asked -ne "ab") { Fail "a download told to stop asked $script:asked" }
# through Windows' proxy when one is set for that address, else directly.
$was = [Net.WebRequest]::DefaultWebProxy
$proxy = New-Object Net.WebProxy "http://127.0.0.1:8899", $true, ([string[]]"b\.example")
[Net.WebRequest]::DefaultWebProxy = $proxy
$script:plan = @("22:0"); $lines = foreach ($u in "https://a.example/f", "https://b.example/f") { Save-File $u "$work\app\part" 10; $script:line }
[Net.WebRequest]::DefaultWebProxy = $was
if ($lines[0] -notlike "* --proxy http://127.0.0.1:8899/ -o *") { Fail "the proxy isn't used: $($lines[0])" }
if ($lines[1] -like "*--proxy*") { Fail "the proxy is used for an address it isn't for: $($lines[1])" }
# the updater has its own copy, to work alone
$same = foreach ($f in "download", "update") { [regex]::Match([IO.File]::ReadAllText("$PSScriptRoot\..\app\$f.ps1").Replace("`r", ""), '(?s)function Proxy-Args.+?\n}\n').Value }
if (-not $same[0] -or $same[0] -cne $same[1]) { Fail "update.ps1's Proxy-Args isn't download.ps1's" }
# without the GPU files captions can start, so those get one round: not minutes of waiting at every offline Start
foreach ($case in @(@($runner, 1), @($whisperSmall, 16))) {
    $script:plan, $script:runs = @("6:0"), 0
    $got = Get-Model $case[0]
    if ($got -ne "Download failed" -or $script:runs -ne $case[1]) { Fail "offline, the $($case[0].Label): $got after $script:runs tries" }
}
"dropped connections ok"

# AMD/Intel mode: without its GPU files captions start all the same (Whisper on the processor); without another, they don't
$loop = $cap.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.ForEachStatementAst] -and "$($_.Variable)" -eq '$m' }
$profileName = "vulkan"; $speech = $whisperSmall, $runner, $whisperGgml
foreach ($case in @(@("GPU speech recognition program", $false), @("speech recognition (GPU)", $false), @("speech recognition (small)", $true), @("translator (NLLB-600M)", $true))) {
    $downloadFailed = $false
    function Get-Model($m) { $script:last = $m.Label; if ($m.Label -eq $case[0]) { "Download failed" } }
    . ([scriptblock]::Create($loop.Extent.Text))
    if ($downloadFailed -ne $case[1] -or (Test-Path -LiteralPath .captions-failed) -ne $case[1]) { Fail "without the $($case[0]): failed $downloadFailed" }
    if (-not $case[1] -and $script:last -ne "translator (NLLB-600M)") { Fail "without the $($case[0]) the downloads end at the $script:last" }
    Remove-Item -LiteralPath .captions-failed -ErrorAction SilentlyContinue
}
"GPU files ok"

# install.ps1 with stand-ins for curl: a short file is kept to resume, a DNS filter (two mirrors' name not found, yet the
# internet works) is named at once and anything else waited out, and the size is the one the app shows progress for
$null = New-Item -ItemType Directory "$work\inst\app"
Copy-Item -LiteralPath "$PSScriptRoot\..\app\install.ps1" "$work\inst\app"
foreach ($case in @(@("a DNS filter", "6,6,6", "200", "Your DNS filter blocks*", 3), @("a DNS filter and a blocked port", "6,6,28", "200", "Your DNS filter blocks*", 3),
                   @("offline", "6,6,6", "000", "Download failed from all 3 mirrors*", 24), @("one name not found", "6,7,7", "200", "Download failed from all 3 mirrors*", 24))) {
    [IO.File]::WriteAllText("$work\inst\engine-download.zip", "part")
    [IO.File]::WriteAllText("$work\inst\app\download.ps1", [IO.File]::ReadAllText("$PSScriptRoot\..\app\download.ps1") + "
        function Start-Sleep {}
        function Fake-Curl { '$($case[2])' }
        `$curl = 'Fake-Curl'
        function Start-Process {
            `$script:n++; [IO.File]::WriteAllText(`"`$top\tries`", `"`$size `$script:n`")
            New-Object psobject -Property @{ ExitCode = ($($case[1]))[(`$script:n - 1) % 3]; Handle = 0 } | Add-Member ScriptMethod WaitForExit { `$true } -PassThru
        }")
    & powershell -NoProfile -ExecutionPolicy Bypass -File "$work\inst\app\install.ps1"
    $why = "$(Get-Content -LiteralPath "$work\inst\.install-error.txt" -ErrorAction SilentlyContinue)"
    $size, $tries = [IO.File]::ReadAllText("$work\inst\tries").Split(" ")
    if ($why -notlike $case[3] -or $tries -ne $case[4]) { Fail "install, $($case[0]): $tries tries, then: $why" }
    if (-not (Test-Path -LiteralPath "$work\inst\engine-download.zip") -or (Test-Path -LiteralPath "$work\inst\.install-step")) { Fail "a short engine download isn't kept: $(Get-ChildItem -LiteralPath "$work\inst" -Name)" }
}
if (-not $ast.Extent.Text.Contains("`$zip.Length, $size }")) { Fail "install.ps1 downloads $size bytes, not what the app shows" }
Pop-Location
Remove-Item -LiteralPath $work -Recurse -Force
"install ok"

# Shortcuts: the app's own lines, on folders in %TEMP% (never the real Desktop, Start menu or taskbar). A Desktop that is
# gone, or a shortcut that can't be saved, must not keep the app from opening
$all = $ast.EndBlock.Statements
$from = $all | Where-Object { $_.Extent.Text -like '$desktop, *' }
$to = $all | Where-Object { $_.Extent.Text -like 'try {*-not $saved *' }
if (-not $from -or -not $to) { Fail "CaptionsApp.ps1 changed, update this test: no shortcuts" }
$code = [IO.File]::ReadAllText("$PSScriptRoot\..\CaptionsApp.ps1").Substring($from.Extent.StartOffset, $to.Extent.EndOffset - $from.Extent.StartOffset)
$code = $code -replace '\[Environment\]::', '[Links]::' -replace '\$PSScriptRoot', '$place'
$links = Join-Path ([IO.Path]::GetTempPath()) "wt-links-$PID"
$saved = $null
class Links {  # as Windows does: no path for a folder that isn't there, unless told not to look
    static [hashtable] $Folders
    static [string] GetFolderPath([string]$name) { $p = [Links]::Folders[$name]; if (Test-Path -LiteralPath $p) { return $p }; return "" }
    static [string] GetFolderPath([string]$name, [string]$option) { if ($option -eq "DoNotVerify") { return [Links]::Folders[$name] }; return [Links]::GetFolderPath($name) }
}
function Note-Error($err) { $script:noted = "$err" }
$appData = $env:APPDATA
$shell = New-Object -ComObject WScript.Shell
$noDrive = "QXZWVUT".ToCharArray() | Where-Object { -not (Test-Path -LiteralPath "${_}:\") } | Select-Object -First 1
# each case: where the Start menu's shortcut leads, the old files left on purpose, and whether an error was noted
$wants = [ordered]@{ "no Desktop drive" = "conhost.exe||False"; "Desktop blocked" = "conhost.exe|Live Captions.lnk|True"; "Start menu blocked" = "none||True"
                     "all fine" = "conhost.exe||False"; "folder moved" = "Hushsub Translate.exe||False"
                     "folder moved, Desktop blocked" = "Hushsub Translate.exe|Live Captions.lnk Private Captions.lnk Private Captions.exe|True"
                     "a folder with odd letters" = "none|Live Captions.lnk|True"; "no shortcuts at all" = "none|Live Captions.lnk|True" }
foreach ($case in $wants.Keys) {
    Remove-Item -LiteralPath $links -Recurse -Force -ErrorAction SilentlyContinue
    $place = "$links\app$(if ($case -like "*odd letters") { "-$([char]0x30C6)$([char]0x0141)" })"  # letters no single code page has
    $exePath, $appIcon = "$place\Hushsub Translate.exe", "$place\app\icon.ico"
    $null = New-Item -ItemType Directory $place, "$links\Desktop", "$links\Programs", "$links\appdata"
    $env:APPDATA = "$links\appdata"
    [Links]::Folders = $folders = @{ Desktop = "$links\Desktop"; Programs = "$links\Programs" }
    $script:noted = $null
    if ($case -eq "no Desktop drive") { $folders.Desktop = "${noDrive}:\Desktop" }
    else {  # the shortcut of an old version, which becomes today's
        $s = $shell.CreateShortcut("$links\Desktop\Live Captions.lnk")
        $s.TargetPath, $s.Arguments = "$env:WINDIR\System32\conhost.exe", "`"$place\CaptionsApp.ps1`""
        $s.Save()
    }
    if ($case -like "*odd letters") { Set-Content -LiteralPath $exePath -Value "x" }
    if ($case -like "folder moved*") {  # the app has its .exe, the one of an older version too, and shortcuts to the old place
        Set-Content -LiteralPath $exePath, "$place\Private Captions.exe" -Value "x"
        foreach ($to in @("Desktop\Private Captions.lnk", "$place\Private Captions.exe"), @("Programs\Hushsub Translate.lnk", "$place\gone\Lost.exe")) {
            $s = $shell.CreateShortcut("$links\$($to[0])"); $s.TargetPath = $to[1]; $s.Save()
        }
    }
    # a folder with the shortcut's name: saving it fails
    if ($case -like "*Desktop blocked") { $null = New-Item -ItemType Directory "$links\Desktop\Hushsub Translate.lnk" }
    if ($case -eq "Start menu blocked") { Remove-Item -LiteralPath "$links\Programs" }
    if ($case -eq "no shortcuts at all") { function New-Object { throw "no WScript.Shell" } }  # turned off on this PC
    Remove-Variable oldExe, lnkPath, startPath -ErrorAction SilentlyContinue  # the app opens anew each time
    $ended = try { Invoke-Expression $code; $null } catch { "$_" }
    Remove-Item -LiteralPath function:New-Object -ErrorAction SilentlyContinue
    $env:APPDATA = $appData
    if ($ended) { Fail "shortcuts, ${case}: the app ends: $ended" }
    if ($lnkPath -ne "$($folders.Desktop)\Hushsub Translate.lnk") { Fail "shortcuts, ${case}: the Desktop one is $lnkPath" }
    $leads = if (Test-Path -LiteralPath $startPath) { Split-Path $shell.CreateShortcut($startPath).TargetPath -Leaf } else { "none" }
    $left = "$links\Desktop\Live Captions.lnk", "$links\Desktop\Private Captions.lnk", "$place\Private Captions.exe" | Where-Object { Test-Path -LiteralPath $_ } | Split-Path -Leaf
    $got = "$leads|$left|$([bool]$script:noted)"
    if ($got -ne $wants[$case]) { Fail "shortcuts, ${case}: $got, not $($wants[$case]) ($script:noted)" }
}
# the Add button, with the Desktop's blocked: the Start menu's is made and the window says which one isn't
$place = "$links\app"
$exePath = "$place\Hushsub Translate.exe"
$null = New-Item -ItemType Directory $lnkPath
$add = $ast.Find({ param($n) $n -is [Management.Automation.Language.InvokeMemberExpressionAst] -and "$($n.Expression)" -eq '$lnkButton' -and "$($n.Member)" -eq "Add_Click" }, $true).Arguments[0].ScriptBlock.GetScriptBlock()
function Ask($text) { $script:asked = $text }
$lnkButton = [pscustomobject]@{ Visibility = "Visible" }
& $add
if (-not (Test-Path -LiteralPath $startPath)) { Fail "the Add button, Desktop blocked: nothing in the Start menu" }
if ($lnkButton.Visibility -ne "Visible" -or $script:asked -notlike "*didn't let the app save $lnkPath. *") { Fail "the Add button, Desktop blocked: $($lnkButton.Visibility), says '$script:asked'" }
Remove-Item -LiteralPath $lnkPath
$script:asked = ""
& $add
if ($lnkButton.Visibility -ne "Collapsed" -or $script:asked -or -not (Test-Path -LiteralPath $lnkPath)) { Fail "the Add button: $($lnkButton.Visibility), says '$script:asked'" }
Remove-Item -LiteralPath $links -Recurse -Force
"shortcuts ok"

# The README's privacy promise, in every mode's profile: the engine's websocket and OSC servers off (no open network
# port: checked live with netstat, the engine has no socket), and nothing saved (no transcript file, no audio). Each
# line once: a missing one would fall back to the engine's default (its websocket server on 127.0.0.1:5000)
if ($profiles.Count -lt 5) { Fail "profiles: $($profiles.Count)" }
foreach ($p in $profiles) {
    $lines = [IO.File]::ReadAllLines($p.FullName)
    foreach ($want in "websocket_ip: '0'", "osc_server_ip: '0'", "transcription_auto_save_file: ''",
                      "transcription_save_audio_dir: ''", "transcription_auto_save_continuous_text: false") {
        $key = $want.Split(":")[0] + ":"
        $have = @($lines | Where-Object { $_.StartsWith($key) })
        if ($have.Count -ne 1 -or $have[0] -cne $want) { Fail "$($p.Name): $key $($have -join ' / ')" }
    }
    # captions nobody has moved open in the middle, 60 pixels above the screen's bottom edge (over the taskbar)
    foreach ($want in "x_position: -1", "y_position: -1", "top: 0", "bottom: 60") {
        $key = $want.Split(":")[0]
        $have = @($lines | Where-Object { $_ -match "^    ${key}: " })
        if ($have.Count -ne 1 -or $have[0].Trim() -cne $want) { Fail "$($p.Name): the captions' first place, $($have -join ' / '), not $want" }
    }
    # the app sets Whisper's precision on these two lines at each Start, so each is there once
    foreach ($key in "whisper_precision: ", "realtime_whisper_precision: ") {
        if (@($lines | Where-Object { $_.StartsWith($key) }).Count -ne 1) { Fail "$($p.Name): $key" }
    }
}
"privacy settings ok"

# Every offline test is run by CI and is in the runbook's list: one left out of either is a test nobody runs
foreach ($doc in ".github\workflows\tests.yml", "docs\runbook.md") {
    $text = [IO.File]::ReadAllText("$PSScriptRoot\..\$doc")
    foreach ($f in Get-ChildItem -LiteralPath $PSScriptRoot -Filter test_*) {
        if (-not $text.Contains("bench/$($f.Name)")) { Fail "$doc doesn't run bench/$($f.Name)" }
    }
}
"test lists ok"

# The runbook names the ruff version CI installs: with a stale one, the lint run here isn't the lint CI runs
$pin = [regex]::Match([IO.File]::ReadAllText("$PSScriptRoot\..\.github\workflows\tests.yml"), 'ruff==(\d+\.\d+\.\d+)').Groups[1].Value
$named = @([regex]::Matches([IO.File]::ReadAllText("$PSScriptRoot\..\docs\runbook.md"), 'ruff[ @](\d+\.\d+\.\d+)') | ForEach-Object { $_.Groups[1].Value })
if (-not $pin -or $named.Count -lt 2 -or ($named | Where-Object { $_ -ne $pin })) { Fail "the runbook's ruff ($($named -join ', ')) is not CI's ($pin)" }
"lint version ok"
