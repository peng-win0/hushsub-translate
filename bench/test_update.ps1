# Offline check of update.ps1: installs release zips built from this folder over a fake older copy in %TEMP%.
# Run with no caption engine running: powershell -NoProfile -ExecutionPolicy Bypass -File bench\test_update.ps1
$ErrorActionPreference = "Stop"
if (Get-Process audioWhisper -ErrorAction SilentlyContinue) { "not run: stop captions first (update.ps1 waits while an engine runs)"; exit 2 }
$src = Split-Path $PSScriptRoot
$t = Join-Path ([IO.Path]::GetTempPath()) "wt-update-test"
$app = "$t\home-$([char]0x30C6)$([char]0x0141)"  # letters no single code page has: Windows' tar can't take them in a path
function Check($ok, $what) { if (-not $ok) { throw "FAIL: $what" }; "ok: $what" }
function Lines($f) { [IO.File]::ReadAllLines($f) }
function Release($ver, $broken) {
    # a GitHub-style release zip: one top folder holding the app
    $rel = "$t\rel-$ver\hushsub-translate-$ver"
    [void](New-Item -ItemType Directory -Force "$rel\app\Profiles")
    foreach ($f in "CaptionsApp.ps1", "app\captions.ps1", "app\download.ps1", "app\update.ps1", "app\Profiles\balanced.yaml") { Copy-Item "$src\$f" "$rel\$f" }
    [IO.File]::WriteAllLines("$rel\app\glossary.txt", [string[]]("# a new comment", "MyWord = Different", "NewWord = New", "OffWord = Shipped"))
    [IO.File]::WriteAllLines("$rel\version.txt", [string[]]$ver)
    if ($broken) { Set-Content "$rel\app\captions.ps1" "function {" }
    & "$env:SystemRoot\System32\tar.exe" -a -cf "$t\$ver.zip" -C "$t\rel-$ver" "hushsub-translate-$ver"
    "$t\$ver.zip"
}
function Run($zip, $ver, [switch]$held) {  # from the name a download gets; $held: another program has it open
    Copy-Item $zip "$app\.update.zip"
    $hold = if ($held) { [IO.File]::Open("$app\.update.zip", "Open", "Read", "Read") }
    & powershell -NoProfile -ExecutionPolicy Bypass -File "$app\app\update.ps1" -Apply -Zip ".update.zip" -Version $ver
    if ($hold) { $hold.Close() }
    "$(Get-Content "$app\.update-error.txt" -ErrorAction SilentlyContinue)"
}

if (Test-Path $t) { Remove-Item $t -Recurse -Force }
[void](New-Item -ItemType Directory "$app\app")
Copy-Item "$src\app\update.ps1" "$app\app\"  # alone, as a newer ZIP brings it to an older app
Set-Content "$app\CaptionsApp.ps1" "# old"
$mine = "MyWord = Min$([char]0xE9) # OffWord = turned off"  # the user's file, lines joined by spaces
[IO.File]::WriteAllLines("$app\app\glossary.txt", [string[]]("MyWord = Min$([char]0xE9)", "# OffWord = turned off"), [Text.Encoding]::Default)  # saved as ANSI by hand
[IO.File]::WriteAllLines("$app\version.txt", [string[]]"1.0.0")

$err = Run (Release "2.0.0" $true) "2.0.0"
Check ($err -like "*broken script*") "a release with a broken script is refused ($err)"
Check ((Get-Content "$app\CaptionsApp.ps1") -eq "# old") "...and nothing changed"
Check (-not (Test-Path "$app\.update")) "...and its temp folder doesn't stay"
$lock = [IO.File]::Open("$app\app\update.ps1", "Open", "Read", "Read")  # held open, as a window holds its icon; after glossary.txt
$err = Run (Release "2.0.0" $false) "2.0.0"
$lock.Close()
Check ($err -like "*nothing was changed*" -and "$(Get-Content "$app\version.txt")" -eq "1.0.0") "a file in use: nothing changed ($err)"
Check ("$([IO.File]::ReadAllLines("$app\app\glossary.txt", [Text.Encoding]::Default))" -eq $mine) "...and the user's words are restored"
$err = Run (Release "2.0.0" $false) "2.1.0"
Check ($err -like "*isn't version 2.1.0*") "a zip of another version is refused"

$err = Run (Release "2.0.0" $false) "2.0.0"
Check (-not $err) "a good release installs ($err)"
Check ("$(Get-Content "$app\version.txt")" -eq "2.0.0" -and "$(Get-Content "$app\.update-done")" -eq "2.0.0") "version.txt and .update-done say 2.0.0"
Check ((Get-FileHash "$app\CaptionsApp.ps1").Hash -eq (Get-FileHash "$src\CaptionsApp.ps1").Hash) "CaptionsApp.ps1 replaced"
Check (Test-Path "$app\app\Profiles\balanced.yaml") "new folders created"
Check (-not (Test-Path "$app\.update-backup")) "the backup doesn't stay after a good update"
$g = Lines "$app\app\glossary.txt"
Check ("$g" -eq "$mine NewWord = New") "glossary keeps the user's lines and adds only new words, not one the user turned off ($g)"
Check (-not (Test-Path "$app\.update") -and -not (Test-Path "$app\.update.zip")) "temp folder and download cleaned"

Remove-Item "$app\.update-done"  # written by an install: it must not come back
$err = Run (Release "2.0.0" $false) "2.0.0"
Check ("$(Lines "$app\app\glossary.txt")" -eq "$mine NewWord = New" -and -not (Test-Path "$app\.update-done")) "the same version again changes nothing"
$err = Run (Release "1.5.0" $false) "1.5.0"
Check (-not $err -and "$(Get-Content "$app\version.txt")" -eq "2.0.0" -and -not (Test-Path "$app\.update-done")) "a lower version is never installed ($err)"
$err = Run (Release "10.0.0" $false) "10.0.0"  # as text, "10.0.0" sorts before "2.0.0"
Check (-not $err -and "$(Get-Content "$app\version.txt")" -eq "10.0.0") "10.0.0 is newer than 2.0.0 and installs ($err)"
Remove-Item "$app\.update-done"
$err = Run (Release "11.0.0" $false) "11.0.0" -held
Check (-not $err -and "$(Get-Content "$app\.update-done" -ErrorAction SilentlyContinue)" -eq "11.0.0") "a download that can't be deleted yet doesn't fail the update ($err)"
Remove-Item "$app\.update-done"
$local = $app  # by its network name: PowerShell's own path of such a folder is no file name for .NET
$app = "\\localhost\" + $app.Substring(0, 1) + "$" + $app.Substring(2)
if (Test-Path -LiteralPath $app) {
    [IO.File]::WriteAllLines("$local\app\glossary.txt", [string[]]"MyWord = Mine")
    $err = Run (Release "12.0.0" $false) "12.0.0"
    Check (-not $err -and "$(Get-Content "$local\version.txt")" -eq "12.0.0" -and "$(Lines "$local\app\glossary.txt")" -like "MyWord = Mine NewWord*") "an app in a network folder updates ($err)"
} else { "skipped: an app in a network folder (no \\localhost share here)" }
Remove-Item $t -Recurse -Force
"ALL PASSED"
