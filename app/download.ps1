# Downloads with Windows' curl, for install.ps1 and captions.ps1 (each loads this file).

# Windows' proxy setting for an address, as curl arguments: curl doesn't read it, so where the internet is only reached
# through one (some offices and VPN apps) every download failed while the browser worked. Nothing without a proxy; one
# that asks for a sign-in still refuses curl
function Proxy-Args($url) {
    $p = try { [Net.WebRequest]::DefaultWebProxy.GetProxy($url) } catch {}
    if ($p -and $p.Authority -ne ([Uri]$url).Authority) { "--proxy", $p.AbsoluteUri }
}

# no address, no connection, a cut-off file, stalled, reset: worth another try. Anything else (22: the server says no) is not
$dropped = 5, 6, 7, 18, 28, 35, 52, 55, 56
# Fetches $out ($size bytes) from the first of $urls that has it, and outlasts a dropped connection. What came is kept
# and resumed (-C -; curl's own --retry throws it away): from the same mirror (5 times) while it sends data, else from the
# next. After a round of all mirrors without a byte it waits, a little longer each time, and ends after 8 such rounds:
# about 5 minutes, longer where the mirrors don't even refuse. $stop gets the round's exit codes and can end it sooner. The caller checks the file, by size and SHA-256.
function Save-File($urls, $out, $size, $stop = { $false }) {
    $have = { [long](Get-Item -LiteralPath $out -ErrorAction SilentlyContinue).Length }
    for ($idle = 0; $idle -lt 8; $idle++) {
        Start-Sleep -Seconds (10 * $idle)
        $codes = @()
        foreach ($url in $urls) {
            for ($try = 1; $try -le 5 -and ($had = & $have) -lt $size; $try++) {
                $proxy = "$(Proxy-Args $url)"
                # ends on a dead connection (no answer in 30 s, <1 KB/s for 60 s)
                $run = Start-Process "$env:SystemRoot\System32\curl.exe" -NoNewWindow -PassThru `
                    -ArgumentList "-L --fail --connect-timeout 30 --speed-limit 1024 --speed-time 60 -C - -s $proxy -o `"$out`" `"$url`""
                $null = $run.Handle  # keep the handle so ExitCode is available later
                while (-not $run.WaitForExit(1000)) { Save-Log }
                $codes += $run.ExitCode
                if ((& $have) -le $had) { break }
                $idle = 0
                if ($run.ExitCode -notin $dropped) { break }
                Start-Sleep -Seconds 5
            }
        }
        # 23: the file can't be written, the disk is full
        if ((& $have) -ge $size -or 23 -in $codes -or -not ($codes | Where-Object { $_ -in $dropped }) -or (& $stop $codes)) { return }
    }
}
