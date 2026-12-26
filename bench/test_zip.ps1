# Offline check of opening the app inside the downloaded ZIP (Explorer runs it from a temp copy): it installs that
# copy in %LOCALAPPDATA%\Programs without asking and opens it there with Install started, the next time opens the installed one, and an
# incomplete copy only says to extract the ZIP. Runs CaptionsApp.ps1's own block with a fake LOCALAPPDATA, dialog and
# Start-Process: never installs or opens anything for real.
# usage: powershell -File bench/test_zip.ps1
$app = Resolve-Path "$PSScriptRoot\.."
$t = Join-Path ([IO.Path]::GetTempPath()) "pc-test-zip-$PID"
$src = "$t\Temp1_hushsub-translate-main.zip\hushsub-translate-main"
function Fail($what) { "FAIL: $what"; Set-Location $app; Remove-Item -LiteralPath $t -Recurse -Force -ErrorAction SilentlyContinue; exit 1 }
$null = New-Item -ItemType Directory $src -Force
Copy-Item -LiteralPath "$app\CaptionsApp.ps1", "$app\version.txt", "$app\app", "$app\Plugins" -Destination $src -Recurse
$ast = [Management.Automation.Language.Parser]::ParseFile("$app\CaptionsApp.ps1", [ref]$null, [ref]$null)
$block = $ast.Find({ param($n) $n -is [Management.Automation.Language.IfStatementAst] -and $n.Clauses[0].Item1.Extent.Text -like '*GetTempPath*' }, $false)
if (-not $block) { Fail "CaptionsApp.ps1 changed, update this test: no ZIP check" }
class Dialog {
    static [string[]] $Asked = @()
    static [string] Show([string]$text, [string]$title, [string]$buttons) { [Dialog]::Asked += $text; return "Yes" }
    static [string] Show([string]$text, [string]$title) { [Dialog]::Asked += $text; return "OK" }
}
$script:launched = $null
function Start-Process { $script:launched = "$args" }
Invoke-Expression ("function Open-Zip {`n" + ($block.Extent.Text -replace '\$PSScriptRoot', '$src' -replace '\[Windows\.MessageBox\]', '[Dialog]') + "`n}")
$env:LOCALAPPDATA = "$t\local"
$target = "$t\local\Programs\Hushsub Translate"
Set-Location -LiteralPath $src

Open-Zip
if ([Dialog]::Asked.Count) { Fail "asked: $([Dialog]::Asked)" }
if (@(Test-Path -LiteralPath "$target\CaptionsApp.ps1", "$target\app\Profiles\balanced.yaml", "$target\Plugins\subtitle_display_plugin.py") -contains $false) { Fail "not copied" }
if (-not "$script:launched".Contains("$target\CaptionsApp.ps1")) { Fail "opened: $script:launched" }
if (-not (Test-Path -LiteralPath "$target\.install-now")) { Fail "Install not started with the same double-click" }
"install ok"

[Dialog]::Asked = @(); $script:launched = $null
$null = New-Item -ItemType File "$target\Hushsub Translate.exe"
Open-Zip
if ([Dialog]::Asked.Count) { Fail "asked again" }
if ("$script:launched" -notlike "*$target\Hushsub Translate.exe*") { Fail "opened: $script:launched" }
Remove-Item -LiteralPath "$target\.install-now"
"open installed ok"

# the installed copy updates itself with its own updater; a newer ZIP brings it a newer one (that may be what is broken)
foreach ($case in @("9.0.0", "10.0.0", $true), @("10.0.0", "10.0.0", $false), @("10.0.0", "9.0.0", $false)) {
    Set-Content -LiteralPath "$target\version.txt" -Value $case[0]
    Set-Content -LiteralPath "$src\version.txt" -Value $case[1]
    Set-Content -LiteralPath "$target\app\update.ps1" -Value "# the installed one"
    Open-Zip
    $new = "$(Get-Content -LiteralPath "$target\app\update.ps1" -TotalCount 1)" -ne "# the installed one"
    if ($new -ne $case[2]) { Fail "$($case[0]) opened from the ZIP of $($case[1]): updater replaced: $new" }
    # with automatic updates off nothing else tells the installed app of the newer version it was opened from
    $told = "$(Get-Content -LiteralPath "$target\.update-latest" -ErrorAction SilentlyContinue)"
    if ($told -ne $(if ($case[2]) { $case[1] } else { "" })) { Fail "$($case[0]) opened from the ZIP of $($case[1]): it was told of version '$told'" }
    Remove-Item -LiteralPath "$target\.update-latest" -ErrorAction SilentlyContinue
}
"updater from a newer ZIP ok"

# a folder with [ or ] in its path: says so and stops
$check = $ast.Find({ param($n) $n -is [Management.Automation.Language.IfStatementAst] -and $n.Clauses[0].Item1.Extent.Text -like '$PSScriptRoot -match*' }, $false)
if (-not $check) { Fail "CaptionsApp.ps1 changed, update this test: no check for [ ]" }
Invoke-Expression ("function Open-In(`$folder) {`n" + ($check.Extent.Text -replace '\$PSScriptRoot', '$folder' -replace '\[Windows\.MessageBox\]', '[Dialog]') + "`n'opened' }")
foreach ($case in @("C:\Apps\Hushsub (1)", $true), @("C:\[Apps]\Hushsub", $false), @("C:\Apps\Hushsub]", $false)) {
    [Dialog]::Asked = @()
    $opened = [bool](Open-In $case[0])
    if ($opened -ne $case[1] -or [Dialog]::Asked.Count -ne [int](-not $case[1])) { Fail "in $($case[0]): opened $opened, said '$([Dialog]::Asked)'" }
}
"folder name ok"

[Dialog]::Asked = @()
Remove-Item -LiteralPath $target, "$src\app\fonts" -Recurse -Force
Open-Zip
if ([Dialog]::Asked.Count -ne 1 -or [Dialog]::Asked[0] -notlike "Extract the ZIP first*") { Fail "incomplete copy: $([Dialog]::Asked)" }
if (Test-Path -LiteralPath $target) { Fail "installed an incomplete copy" }
"incomplete ok"

# only the .bat was unpacked (7-Zip and others, when it is opened inside the ZIP): it says so instead of closing without a word
$alone = "$t\7zO (1)"
$null = New-Item -ItemType Directory $alone
Copy-Item -LiteralPath "$app\Hushsub Translate.bat" $alone
$said = "" | & "$alone\Hushsub Translate.bat"
if ($LASTEXITCODE -ne 1 -or "$said" -notlike "*Extract the ZIP first*") { Fail "the .bat alone: exit $LASTEXITCODE, said '$said'" }
"bat alone ok"
Set-Location $app
Remove-Item -LiteralPath $t -Recurse -Force
"zip ok"
