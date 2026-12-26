# Downloads the Whispering Tiger engine (v1.3.20.1, ~5 GB) and unpacks it into the app's folder. Run by CaptionsApp.ps1
# on first start; safe to run again (resumes the download, never overwrites this app's own files).
# Models download on each mode's first Start (captions.ps1).
# URLs and SHA256: the engine's .current_platform.yaml (+ s3.libs.space, where the engine fetches its models); the zip unpacks flat (audioWhisper\, toolchain\, ...) like
# the official UI does it (whispering-ui UpdateUtility/UpdateCheck.go).
$ErrorActionPreference = "Stop"
$top = Split-Path $PSScriptRoot  # the app's folder: this script is in its app\
trap { Set-Content -LiteralPath "$top\.install-error.txt" -Value "$_"; exit 1 }  # shown by the app
Set-Location -LiteralPath $top
function Installed { (Test-Path -LiteralPath "audioWhisper\audioWhisper.exe", "audioWhisper\_internal") -notcontains $false }  # the .exe alone, back from an antivirus, is no engine
function Clear-Old { foreach ($d in "audioWhisper", "toolchain") { if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force } } }
if (Installed) { return }
# left by a run that was cut off: up to 8.8 GB of room the download may need
Remove-Item -LiteralPath ".install-step" -ErrorAction SilentlyContinue
if (Test-Path -LiteralPath ".install") { Remove-Item -LiteralPath ".install" -Recurse -Force }
$zip = "engine-download.zip"
$size = 5122715193  # also in CaptionsApp.ps1, for the progress
$sha256 = "A0BBD5DD59B5CC1014F473580F07EEBEFFC44309A343EADFD7A5C0935FC25545"
$urls = "https://eu2.contabostorage.com/bf1a89517e2643359087e5d8219c0c67:projects/whispering/whispering-tiger1.3.20.1_win.zip",
        "https://usc1.contabostorage.com/8fcf133c506f4e688c7ab9ad537b5c18:projects/whispering/whispering-tiger1.3.20.1_win.zip",
        "https://s3.libs.space:9000/projects/whispering/whispering-tiger1.3.20.1_win.zip"  # the engine author's own server, last: port 9000 is blocked on some networks
$curl, $tar = "$env:SystemRoot\System32\curl.exe", "$env:SystemRoot\System32\tar.exe"  # Windows' own: Git's tar can't unzip
function Save-Log {}  # captions.ps1 has one: Save-File calls it while curl runs
. "$PSScriptRoot\download.ps1"
$script:blocked = $false
Save-File $urls $zip $size {
    # DNS filters (Cloudflare 1.1.1.1 for Families / WARP, some NextDNS or Pi-hole lists) block the mirrors' host: no name
    # was found (6) for the first two though the internet works. Trying again is no use then
    param($codes)
    $script:blocked = @($codes -eq 6).Count -ge 2 -and (& $curl @(Proxy-Args "https://github.com") -s -o NUL -w "%{http_code}" --max-time 10 https://github.com) -ne "000"
    $script:blocked
}
if ([long](Get-Item -LiteralPath $zip -ErrorAction SilentlyContinue).Length -lt $size) {  # the part stays, to resume
    if ($script:blocked) { throw "Your DNS filter blocks contabostorage.com, where the engine is hosted (Cloudflare WARP / 1.1.1.1 for Families, NextDNS, Pi-hole or antivirus web protection). Allow that site or pause the filter while installing." }
    throw "Download failed from all 3 mirrors. Check the internet connection and the free disk space."
}
Set-Content -LiteralPath ".install-step" -Value "verify"
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $sha256) {
    Remove-Item -LiteralPath ".install-step", $zip
    throw "The download was damaged and has been deleted."
}
if (Installed) {  # back while this downloaded (allowed in the antivirus): keep that one
    foreach ($f in $zip, ".install-step") { Remove-Item -LiteralPath $f -ErrorAction SilentlyContinue }
    return
}
Set-Content -LiteralPath ".install-step" -Value "unpack"
# An audioWhisper\ that lost its program would keep the new one from moving in; its toolchain\ may have lost files too.
# Before unpacking: the new files need the room these take (8.8 GB)
Clear-Old
$tmp = New-Item -ItemType Directory ".install"
& $tar -xf $zip -C ".install"  # not the full path: Windows' tar can't open one with letters outside the PC's code page
if ($LASTEXITCODE -ne 0) { Expand-Archive -LiteralPath $zip -DestinationPath $tmp.FullName -Force }
$exe = Get-ChildItem -LiteralPath $tmp.FullName -Recurse -Filter "audioWhisper.exe" | Select-Object -First 1
# the zip's hash matched, so it had the program: something on this PC took it. The zip stays, the next Install unpacks it again
$taken = "The engine's program, audioWhisper.exe, disappeared while it was installed: most likely your antivirus removed it. Allow it there first (the download is kept)."
if (-not $exe) { throw $taken }
# Keep this app's own files (Plugins\, Profiles\, ...) where names clash.
# audioWhisper\ last: its .exe is what counts as installed, so a move that fails before it (toolchain\ locked by
# antivirus) runs again on the next Install instead of leaving the engine without ffmpeg
Clear-Old  # again: an antivirus can put the old .exe back meanwhile, and the new folder would then stay out
Get-ChildItem -LiteralPath $exe.Directory.Parent.FullName -Force | Where-Object { -not (Test-Path -LiteralPath $_.Name) } |
    Sort-Object { $_.Name -eq $exe.Directory.Name } | Move-Item -Destination $top
if (-not (Installed)) { throw $taken }
# installed: one that stays (held by an antivirus) is no failure, and mustn't keep the 4.8 GB zip
foreach ($f in $zip, ".install-step", ".install") { Remove-Item -LiteralPath $f -Recurse -Force -ErrorAction SilentlyContinue }
