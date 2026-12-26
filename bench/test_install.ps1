# Offline check of install.ps1: the real script, its addresses, hash and size pointed at a small local zip laid out like the
# engine's, in a folder in %TEMP%. Nothing is downloaded.
# usage: powershell -NoProfile -ExecutionPolicy Bypass -File bench\test_install.ps1
$ErrorActionPreference = "Stop"
$t = Join-Path ([IO.Path]::GetTempPath()) "wt-install-test"
$app = "$t\home-$([char]0x30C6)$([char]0x0141)"  # letters no single code page has: Windows' tar can't take them in a path
function Check($ok, $what) { if (-not $ok) { throw "FAIL: $what" }; "ok: $what" }
function Engine($name, $exe) {
    [void](New-Item -ItemType Directory "$t\$name\audioWhisper\_internal", "$t\$name\toolchain", "$t\$name\Plugins")
    foreach ($f in "audioWhisper\_internal\new.dll", "toolchain\ffmpeg.txt", "Plugins\theirs.py") { Set-Content "$t\$name\$f" "engine" }
    if ($exe) { Set-Content "$t\$name\audioWhisper\audioWhisper.exe" "engine" }
    & "$env:SystemRoot\System32\tar.exe" -a -cf "$t\$name.zip" -C "$t\$name" audioWhisper toolchain Plugins
}
function Broken-Home {  # an install whose program is gone, and a plugin of the app's own
    if (Test-Path -LiteralPath $app) { Remove-Item -LiteralPath $app -Recurse -Force }
    [void](New-Item -ItemType Directory "$app\app", "$app\audioWhisper\_internal", "$app\toolchain", "$app\Plugins")
    Set-Content -LiteralPath "$app\audioWhisper\old.dll", "$app\toolchain\old.txt" "old"
    Set-Content -LiteralPath "$app\Plugins\mine.py" "mine"
    Copy-Item -LiteralPath "$PSScriptRoot\..\app\download.ps1" "$app\app"
}
function Install($zip, $address) {
    $text = [IO.File]::ReadAllText("$PSScriptRoot\..\app\install.ps1")
    $url, $sha, $bytes = '"https://[^"]+_win\.zip"', '\$sha256 = "[0-9A-F]{64}"', '\$size = \d{10}'
    if ([regex]::Matches($text, $url).Count -ne 3 -or [regex]::Matches($text, $sha).Count -ne 1 -or [regex]::Matches($text, $bytes).Count -ne 1) { throw "FAIL: install.ps1's addresses, hash and size were not found" }
    $text = ($text -replace $url, "`"$(([Uri]"$t\$address").AbsoluteUri)`"") -replace $sha, "`$sha256 = `"$((Get-FileHash "$t\$zip").Hash)`"" -replace $bytes, "`$size = $((Get-Item "$t\$zip").Length)"
    [IO.File]::WriteAllText("$app\app\install.ps1", $text)
    Remove-Item -LiteralPath "$app\.install-error.txt" -ErrorAction SilentlyContinue  # as the app does
    Push-Location
    & "$app\app\install.ps1"
    Pop-Location
    "$(Get-Content -LiteralPath "$app\.install-error.txt" -ErrorAction SilentlyContinue)"
}
function Here($f) { Test-Path -LiteralPath "$app\$f" }
function Expand-Archive { throw "tar didn't unpack it" }  # the slow way out, for a zip Windows' tar can't unpack

if (Test-Path $t) { Remove-Item $t -Recurse -Force }
Engine "good" $true
Engine "noexe" $false
Set-Content "$t\bad.zip" "no zip"

Broken-Home
$err = Install "good.zip" "good.zip"
Check (-not $err -and (Here "audioWhisper\audioWhisper.exe")) "an engine folder without its program is installed again ($err)"
Check ((Here "audioWhisper\_internal\new.dll") -and -not (Here "audioWhisper\old.dll")) "...as a whole, not mixed with the old one"
Check ((Here "toolchain\ffmpeg.txt") -and -not (Here "toolchain\old.txt")) "...its toolchain too"
Check ((Here "Plugins\mine.py") -and -not (Here "Plugins\theirs.py")) "...and the app's own files stay"
Check (-not ((Here "engine-download.zip") -or (Here ".install") -or (Here ".install-step"))) "...and the download and temp folder don't"

# the first time: nothing to clear away
Broken-Home
Remove-Item -LiteralPath "$app\audioWhisper", "$app\toolchain" -Recurse
$err = Install "good.zip" "good.zip"
Check (-not $err -and (Here "audioWhisper\audioWhisper.exe")) "a first install ($err)"

# an unpack that fails: the broken engine's room was free for it, and the next try starts by clearing what it left
Broken-Home
$err = Install "bad.zip" "bad.zip"
Check ($err -like "*tar didn't unpack it*" -and -not ((Here "audioWhisper") -or (Here "toolchain"))) "the broken engine goes before the new one is unpacked ($err)"
Remove-Item -LiteralPath "$app\engine-download.zip"
$left = Here ".install"
$err = Install "good.zip" "nowhere.zip"
Check ($err -like "Download failed*" -and $left -and -not (Here ".install")) "a half-unpacked engine goes before the download ($err)"

# the program comes back while the download runs (allowed in the antivirus): that engine stays as it is
Broken-Home
$err = & {
    function Get-FileHash($Path, $LiteralPath, $Algorithm) {  # -LiteralPath: install.ps1's own call, after the download
        if ($LiteralPath) { Set-Content -LiteralPath "$app\audioWhisper\audioWhisper.exe" "allowed" }
        Microsoft.PowerShell.Utility\Get-FileHash -LiteralPath "$Path$LiteralPath"
    }
    Install "good.zip" "good.zip"
}
Check (-not $err -and (Here "audioWhisper\old.dll") -and (Get-Content -LiteralPath "$app\audioWhisper\audioWhisper.exe") -eq "allowed") "a program that comes back during the download is kept ($err)"
Check (-not ((Here "engine-download.zip") -or (Here ".install") -or (Here ".install-step"))) "...and the download isn't"

# only the .exe comes back, without the engine's libraries, and while the new engine is unpacked: the new one goes in whole
Broken-Home
Remove-Item -LiteralPath "$app\audioWhisper" -Recurse
[void](New-Item -ItemType Directory "$app\audioWhisper")
Set-Content -LiteralPath "$app\audioWhisper\audioWhisper.exe" "allowed"
$err = Install "good.zip" "good.zip"
Check (-not $err -and (Here "audioWhisper\_internal\new.dll")) "the .exe alone is no engine ($err)"
Broken-Home
$err = & {
    function Get-ChildItem($LiteralPath, $Filter, [switch]$Recurse, [switch]$Force) {  # -Filter: install.ps1's look for the unpacked .exe
        if ($Filter) {
            [void](New-Item -ItemType Directory "$app\audioWhisper", "$app\toolchain")
            Set-Content -LiteralPath "$app\audioWhisper\audioWhisper.exe", "$app\toolchain\old.txt" "allowed"
        }
        Microsoft.PowerShell.Management\Get-ChildItem @PSBoundParameters
    }
    Install "good.zip" "good.zip"
}
Check (-not $err -and (Here "audioWhisper\_internal\new.dll") -and -not (Here "toolchain\old.txt")) "...nor when it comes back during the unpack ($err)"

# a file that can't be moved (held by an antivirus): the program isn't in place yet, so Install runs again
Broken-Home
$err = & {
    function Move-Item {
        param([Parameter(ValueFromPipeline)]$Item, $Destination)
        process {
            if ($Item.Name -eq "toolchain") { throw "in use" }
            Microsoft.PowerShell.Management\Move-Item -LiteralPath $Item.FullName -Destination $Destination
        }
    }
    Install "good.zip" "good.zip"
}
Check ($err -like "*in use*" -and -not (Here "audioWhisper\audioWhisper.exe")) "a move that fails doesn't count as installed ($err)"

# installed, but a file of the temp folder is held: no failure, and the 4.8 GB zip doesn't stay
Broken-Home
$held = @{}
$err = & {
    function Move-Item {
        param([Parameter(ValueFromPipeline)]$Item, $Destination)
        process {
            Microsoft.PowerShell.Management\Move-Item -LiteralPath $Item.FullName -Destination $Destination
            if (-not $held.File) { $held.File = [IO.File]::Open("$app\.install\Plugins\theirs.py", "Open", "Read", "None") }
        }
    }
    Install "good.zip" "good.zip"
}
$held.File.Close()
Check (-not $err -and (Here "audioWhisper\audioWhisper.exe") -and -not (Here "engine-download.zip")) "a temp file that stays is no failed install, and the zip goes ($err)"

# antivirus takes the program while it is unpacked: the zip was whole (its hash matched), so it stays for the next try
Broken-Home
$err = Install "noexe.zip" "noexe.zip"
Check ($err -like "*antivirus*" -and $err -notlike "*delete*" -and (Here "engine-download.zip")) "a program gone after unpacking: says why, keeps the download ($err)"

# ...or right after it is moved into place
Broken-Home
$err = & {
    function Move-Item {
        param([Parameter(ValueFromPipeline)]$Item, $Destination)
        process {
            Microsoft.PowerShell.Management\Move-Item -LiteralPath $Item.FullName -Destination $Destination
            Remove-Item -LiteralPath "$Destination\audioWhisper\audioWhisper.exe" -ErrorAction SilentlyContinue
        }
    }
    Install "good.zip" "good.zip"
}
Check ($err -like "*antivirus*" -and (Here "engine-download.zip")) "a program gone after the move: says why, keeps the download ($err)"
# allowed now, and only that file comes back; the address answers nothing, so only the kept download can do it
Remove-Item -LiteralPath "$app\audioWhisper\_internal" -Recurse
Set-Content -LiteralPath "$app\audioWhisper\audioWhisper.exe" "allowed"
$err = Install "good.zip" "nowhere.zip"
Check (-not $err -and (Here "audioWhisper\_internal\new.dll")) "...and the next Install uses it, without downloading again ($err)"
Remove-Item $t -Recurse -Force
"ALL PASSED"
