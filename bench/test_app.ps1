# Offline check that the app window builds: the XAML parses, startup runs without an error, Help draws README.md,
# the theme and tab switches work, and questions and tooltips draw in the theme. Before and after the engine's install.
# Runs a temp copy of the app (never the real folder, settings or shortcuts) and never shows the window (its questions
# open off screen). update.ps1 checks only that scripts parse, so this
# is what keeps a release that can't open from reaching auto-update.
# usage: powershell -File bench/test_app.ps1
$app = Resolve-Path "$PSScriptRoot\.."
function Fail($what) { "FAIL: $what"; Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue; exit 1 }
foreach ($installed in $false, $true) {
    $root = Join-Path ([IO.Path]::GetTempPath()) "pc-test-app-$PID"
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
    $null = New-Item -ItemType Directory $root
    Copy-Item -LiteralPath ("CaptionsApp.ps1", "version.txt", "README.md", "LICENSE", "app", "Plugins" | ForEach-Object { "$app\$_" }) -Destination $root -Recurse
    Copy-Item -LiteralPath "$app\app\icon.ico" "$root\app.ico"  # left by 1.5.1 or older
    # an older updater installed app\ over 1.5.2: the old files stay, the users words are at the top
    Copy-Item -LiteralPath "$app\app\captions.ps1", "$app\app\Profiles", "$app\app\fonts" -Destination $root -Recurse
    [IO.File]::WriteAllLines("$root\glossary.txt", [string[]]"Mine = Mine$([char]0xE9)", [Text.Encoding]::Default)  # saved as ANSI
    $null = New-Item -ItemType Directory "$root\.update-backup"; Set-Content -LiteralPath "$root\.update-done" -Value "9.9.9"  # an older updater just ran
    # no update check from the copy; a look chosen in 1.7.0 or older (saved as "theme") gives way to Dark, a newer one stays
    $look = if ($installed) { '"look": "Light"' } else { '"theme": "Light"' }
    Set-Content -LiteralPath "$root\app-settings.json" -Value "{`"autoUpdate`": false, $look}"
    $s = [IO.File]::ReadAllText("$app\CaptionsApp.ps1")
    if ($s -match '\[Windows\.MessageBox\]::Show\(\$win') { Fail "a question uses a system message box, which stays light in Dark: use Ask" }
    $patches = @(
        @('if ($PSScriptRoot -like "$([IO.Path]::GetTempPath())*")', 'if ($false)'),  # the copy is in the temp folder
        @('"Local\PrivateCaptionsApp"', '"Local\PrivateCaptionsAppTest"'),          # an open app doesn't stop the test
        @('trap { [void][Windows.MessageBox]::Show("Hushsub Translate failed to start:`n$_", "Hushsub Translate"); break }',
          'trap { "$_ $($_.InvocationInfo.PositionMessage)" | Set-Content "$PSScriptRoot\fail.txt"; break }'),
        @('try { Build-Exe } catch {}', ''),                                            # test_exe.ps1 checks that
        # this window opens 0 s (the engine in place) or 60 s after the last one told its engine to close, and one still runs
        @('$last = Get-Item -LiteralPath ".captions-paused" -ErrorAction SilentlyContinue', @'
$engineWas = ${function:Engine-Running}; function Engine-Running { $true }
Set-Content -LiteralPath ".captions-paused" -Value ""
(Get-Item -LiteralPath ".captions-paused").LastWriteTime = [DateTime]::Now.AddSeconds($(if (Engine-Installed) { 0 } else { -60 }))
$last = Get-Item -LiteralPath ".captions-paused" -ErrorAction SilentlyContinue
'@),
        @('[void]$win.ShowDialog()', @'
if (Engine-Installed) { if ($statusTitle.Text -ne "Off" -or -not $script:stopping) { throw "reopened while the last engine still closes, the window says: $($statusTitle.Text)" } }
elseif ($script:stopping) { throw "an engine that isn't ours counts as the last window's" }
if (Engine-Installed) {  # Start pressed, but that engine is someone else's and stays
    $script:restart = $true; & $tick
    if (-not $script:restart) { throw "Start doesn't wait for the last engine" }
    $script:stopAt = [DateTime]::Now.AddSeconds(-31); & $tick
    if ($script:restart -or $statusText.Text -notlike "Another caption engine*") { throw "Start waits for good for an engine that isn't ours: $($statusTitle.Text)" }
}
Set-Item function:Engine-Running $engineWas; $script:stopping = $null; Remove-Item -LiteralPath ".captions-paused"
$chips = foreach ($row in @("Looks", "Budgets") + @($styleOptions.Keys)) { foreach ($r in $win.FindName($row).Children) { [Windows.Automation.Peers.UIElementAutomationPeer]::CreatePeerForElement($r).GetName() } }
$twice = @($chips | Group-Object | Where-Object { $_.Count -gt 1 } | ForEach-Object { $_.Name })
if ($chips.Count -lt 40 -or $twice) { throw "a screen reader can't tell these options apart ($($chips.Count) in all): $($twice -join ', ')" }
foreach ($n in "Font color: White", "Theme: Dark", "GPU use: 25%") { if ($n -notin $chips) { throw "no option is read as ${n}: $($chips -join ', ')" } }
$want = if (Engine-Installed) { "Light" } else { "Dark" }  # the run's settings file, above
if ($script:look -ne $want -or $script:dark -ne ($want -eq "Dark")) { throw "opened $script:look (dark: $script:dark), not $want" }
Save-Settings
if ((Get-Content -LiteralPath $settingsFile -Raw | ConvertFrom-Json).look -ne $want) { throw "the look is saved where it isn't read: $(Get-Content -LiteralPath $settingsFile -Raw)" }
Show-Help $true
if ($helpBody.Children.Count -lt 10) { throw "Help has $($helpBody.Children.Count) parts" }
Show-Help $false
Set-Theme (-not $script:dark); Set-Theme (-not $script:dark)
$win.FindName("AppTabButton").IsChecked = $true; $win.FindName("CaptionTabButton").IsChecked = $true
& $tick
$about = { $win.FindName("PrivacyPoints").Children[0].Children[1].Text }  # About's first point follows the chatbox switch
$toggle = { param($on) $chatbox.IsChecked = $on; $chatbox.RaiseEvent((New-Object Windows.RoutedEventArgs ([Windows.Controls.Primitives.ButtonBase]::ClickEvent))) }
& $toggle $true
if ((& $about) -notlike "*VRChat chatbox.") { throw "About says nothing is sent with the VRChat chatbox on: $(& $about)" }
& $toggle $false
if ((& $about) -notlike "*Nothing is recorded or sent.") { throw "About still names the chatbox once it is off: $(& $about)" }
$wordsBox.Text += "`r`nx = y"; if (((Word-Lines $wordsBox.Text) -join "`n") -eq $script:savedWords) { throw "unsaved words not noticed" }
try { ([IO.File]::Open("$PSScriptRoot\app\icon.ico", "Open", "ReadWrite", "Read")).Close() } catch { throw "the open window locks icon.ico: updates would fail" }
if (@(Test-Path -LiteralPath "$PSScriptRoot\app.ico","$PSScriptRoot\captions.ps1", "$PSScriptRoot\Profiles", "$PSScriptRoot\fonts", "$PSScriptRoot\glossary.txt") -contains $true) { throw "an old file stayed at the top" }
if ("$(Get-Content -LiteralPath "$PSScriptRoot\app\glossary.txt" -Encoding UTF8)" -ne "Mine = Mine$([char]0xE9)") { throw "the users ANSI words didnt move into app as UTF-8" }
if (($wordsBox.Text -split "`r`n")[0] -ne "Mine = Mine$([char]0xE9)") { throw "an ANSI glossary read as: $($wordsBox.Text)" }
$words = "$PSScriptRoot\app\glossary.txt"; $before, $wasSaved = [IO.File]::ReadAllText($words), $script:savedWords
function Hold($do, $share = "None") { $lock = [IO.File]::Open($words, "Open", "Read", $share); try { $null = & $do } finally { $lock.Close() } }  # as another program would
Hold { Save-Words "x = y" } "Read"  # it can be read, not written
if ($wordsNote.Text -notlike "Not saved*Try again.") { throw "words not saved in a file open for reading, and the window says: $($wordsNote.Text)" }
Hold { Save-Words "x = y" }
if ([IO.File]::ReadAllText($words) -cne $before -or $wordsNote.Text -notlike "Not saved*Try again.") { throw "words saved while the file is held: $($wordsNote.Text)" }
Save-Words "x = y"
if ($wordsNote.Text -ne "Saved.") { throw "words can't be saved once the file is free again: $($wordsNote.Text)" }
[IO.File]::WriteAllText($words, $before)
$script:savedWords = $null; Hold { Read-Words }  # held as the window opened
Save-Words "x = y"
if ([IO.File]::ReadAllText($words) -cne $before) { throw "Save erased the words the window never read" }
if ($wordsNote.Text -notlike "Not saved*open it again.") { throw "words not saved, and the window says: $($wordsNote.Text)" }
$script:wordsUnread = $script:wordsLocked = $false; $wordsNote.Text = ""; $script:savedWords = $wasSaved
# an update is in and the window would reopen: never while unsaved words can't be saved
function Start-Process { $script:reopened = $true; throw "reopens" }
$reopen = { $script:reopened = $false; $script:updater = [pscustomobject]@{ HasExited = $true }; Set-Content -LiteralPath ".update-done" -Value "9.9.9"; try { & $tick } catch {}; $script:reopened }
$typed = $wordsBox.Text; Hold { $script:lost = & $reopen }
if ($script:lost -or $wordsNote.Text -notlike "Not saved*") { throw "an update reopens the window and drops unsaved words: $($wordsNote.Text)" }
if ($wordsBox.Text -cne $typed -or ((Word-Lines $typed) -join "`n") -eq $script:savedWords) { throw "after an update, closing doesn't ask about the unsaved words" }
if ("$($captionTab.Visibility) $($appTab.Visibility)" -ne "Visible Collapsed") { throw "words not saved: the note isn't in view, the Captions page is $($captionTab.Visibility), the App page $($appTab.Visibility)" }
$oursWas = ${function:Ours-Open}
function Ours-Open { $true }
if (& $reopen) { throw "a finished update reopens the window while captions run" }
Set-Item function:Ours-Open $oursWas
$bestWas = ${function:Start-Best}; function Start-Best {}
$script:restart = $true  # their console closed to start again with other settings
if (& $reopen) { throw "a finished update reopens the window and the captions don't start again" }
$script:restart = $false; Set-Item function:Start-Best $bestWas
if (-not (& $reopen)) { throw "an update doesn't reopen the window once the words are saved" }
Remove-Item function:Start-Process; Remove-Item -LiteralPath ".update-done"; $script:updater = $null
[IO.File]::WriteAllText($words, $before); $wordsNote.Text = ""; $script:savedWords = $wasSaved
if (-not (Engine-Installed)) {  # else the app ends that install, and it is this process
    $script:installer = Get-Process -Id $PID; & $tick  # an install that got no byte yet: its bar and "No data" need a total
    if (-not $script:dlMark) { throw "an install without a byte yet shows no progress" }
    $script:installer = $script:dlMark = $null
}
function Start-Best { $script:started = "Start-Best" }; function Start-Install { $script:started = "Start-Install" }; function Engine-Running { $false }
$click = { $script:clicked = $null; $script:started = $null; $button.RaiseEvent((New-Object Windows.RoutedEventArgs ([Windows.Controls.Primitives.ButtonBase]::ClickEvent))); $script:started }
$script:updater, $script:updateApply = (Get-Process -Id $PID), $true  # an update that began installing this second
$during = & $click
$script:updater, $script:updateApply = $null, $false
if ($during) { throw "Start pressed while an update installs ran $during" }
if (-not (& $click)) { throw "Start pressed with no update did nothing, so the check above checks nothing" }
# the Move buttons (for people who can't drag the captions): on only while captions show, each asks the plugin for its own move
if ($moveButtons.IsEnabled) { throw "Move buttons on while captions are off" }
function Ours-Open { $true }
& $tick
if (-not $moveButtons.IsEnabled) { throw "Move buttons off while captions are on" }
$asked = foreach ($b in $moveButtons.Children) { if ($b -is [Windows.Controls.Button]) {
    $b.RaiseEvent((New-Object Windows.RoutedEventArgs ([Windows.Controls.Primitives.ButtonBase]::ClickEvent)))
    "$([Windows.Automation.AutomationProperties]::GetName($b)): $(Get-Content -LiteralPath "$PSScriptRoot\.captions-move")" } }
if (($asked -join "; ") -ne "Move captions left: -40 0; Move captions right: 40 0; Move captions up: 0 -40; Move captions down: 0 40") { throw "Move buttons asked for: $($asked -join '; ')" }
Set-Content -LiteralPath "$PSScriptRoot\.captions-paused" -Value ""
& $tick
if ($moveButtons.IsEnabled) { throw "Move buttons on while captions are paused" }
if (Engine-Installed) {
    $was = $script:browser; $script:app, $script:browser = "chrome", "vlc"; & $tick
    if ($statusText.Text -notlike "*in VLC*") { throw "after Stop, with VLC picked, the window says: $($statusText.Text)" }
    $script:app, $script:browser = $null, $was
}
if (Engine-Installed) {  # Stop pauses the engine; after a failed start ("Press Stop, then Start") it closes it, so Start starts anew
    Remove-Item -LiteralPath "$PSScriptRoot\.captions-paused"
    $null = & $click
    if (-not $script:stopping) { throw "Stop with no engine yet left its console waiting: it would load an engine later" }
    $script:stopping = $null; Remove-Item -LiteralPath "$PSScriptRoot\.captions-paused"
    function Engine-Running { $true }
    $null = & $click
    if ($script:stopping -or -not (Test-Path -LiteralPath "$PSScriptRoot\.captions-paused")) { throw "Stop while captions run didn't pause them" }
    Remove-Item -LiteralPath "$PSScriptRoot\.captions-paused"; Set-Content -LiteralPath "$PSScriptRoot\.captions-failed" -Value "Download failed"
    $null = & $click
    if (-not $script:stopping) { throw "Stop after a failed start left its console open: Start would only resume it" }
    $script:stopping = $null; Remove-Item -LiteralPath "$PSScriptRoot\.captions-failed"
    function Engine-Running { $false }
}
# a paused engine stays loaded while a newer version is only known (Start resumes at once); it closes for an update
# that is about to install: auto-update on, or Update now pressed. The update itself is a stand-in: nothing goes online
function Start-Update($apply) { $script:updateRan = "$apply" }
$pressUpdate = { $updateButton.RaiseEvent((New-Object Windows.RoutedEventArgs ([Windows.Controls.Primitives.ButtonBase]::ClickEvent))) }
Set-Content -LiteralPath "$PSScriptRoot\.captions-paused", "$PSScriptRoot\.captions-ready" -Value ""
Set-Content -LiteralPath "$PSScriptRoot\.update-latest" -Value "99.0.0"
& $tick
if ($script:stopping) { throw "a newer version closed the paused engine though no update installs" }
if ($updateButton.Content -ne "Update now" -or -not $updateButton.IsEnabled) { throw "Update now can't be pressed while the engine only waits paused" }
if ($updateText.Text -ne "Version 99.0.0 is available.") { throw "with auto-update off the window says: $($updateText.Text)" }
$appTabButton = $win.FindName("AppTabButton")
if ($appTabButton.Content -ne "App (update)") { throw "with auto-update off the first page doesn't say a newer version waits: $($appTabButton.Content)" }
$script:managed = $true; & $tick; $managedTab = $appTabButton.Content; $script:managed = $false
if ($managedTab -ne "App") { throw "updates are the organization's, yet the tab says $managedTab" }
Remove-Item -LiteralPath "$PSScriptRoot\.captions-paused"
& $tick
if ($updateButton.IsEnabled) { throw "Update now can be pressed under running captions" }
Set-Content -LiteralPath "$PSScriptRoot\.captions-paused" -Value ""
$autoUpdate.IsChecked = $true
& $tick
if (-not $script:stopping) { throw "auto-update left the paused engine open: the newer version never installs" }
if ($appTabButton.Content -ne "App") { throw "auto-update installs it by itself, yet the tab says $($appTabButton.Content)" }
if ($script:updateRan) { throw "auto-update began with the engine still open" }
$autoUpdate.IsChecked = $false; $script:stopping = $null
& $pressUpdate
if (-not $script:stopping) { throw "Update now left the paused engine open" }
if ($script:updateRan) { throw "Update now began with the engine still open" }
if ($updateButton.IsEnabled) { throw "Update now can be pressed twice" }
if ($updateText.Text -ne "Version 99.0.0 is available: it installs once captions are off.") { throw "after Update now the window says: $($updateText.Text)" }
function Ours-Open { $false }  # the engine has closed (and nothing is left to stop as the test ends)
& $tick
if ($script:updateRan -ne "True") { throw "Update now, pressed while paused, didn't install once the engine had closed" }
$script:updateRan = $null
& $tick
if ($script:updateRan) { throw "one press of Update now installed twice" }
# icons are decoration beside a label: on no page is a screen reader read their private-use characters, or Tab stopped on one
function Drawn($e) { $e; for ($i = 0; $i -lt [Windows.Media.VisualTreeHelper]::GetChildrenCount($e); $i++) { Drawn ([Windows.Media.VisualTreeHelper]::GetChild($e, $i)) } }
$icons = @{}; $stops = @()
foreach ($page in { }, { $win.FindName("AppTabButton").IsChecked = $true }, { Show-Help $true }) {
    & $page
    $win.Content.Measure((New-Object Windows.Size 800, 100000)); $win.Content.Arrange((New-Object Windows.Rect 0, 0, 800, 100000)); $win.Content.UpdateLayout()
    foreach ($e in Drawn $win.Content) {
        if ($e.GetType() -eq [Windows.Controls.Control] -and $e.Focusable) { $stops += $e }
        $peer = if ($e -is [Windows.UIElement]) { [Windows.Automation.Peers.UIElementAutomationPeer]::CreatePeerForElement($e) }
        if ($peer -and $peer.GetName() -match "[$([char]0xE000)-$([char]0xF8FF)]") { $icons[$e] = $peer.IsControlElement() -or $peer.IsContentElement() }
    }
}
$read = @($icons.Keys | Where-Object { $icons[$_] })
if ($icons.Count -lt 20) { throw "only $($icons.Count) icons found on the three pages: this check checks nothing" }
if ($read) { throw "a screen reader is read $($read.Count) of $($icons.Count) icons: $(($read | ForEach-Object { '{0:X}' -f [int]$_.Text[0] }) -join ' ')" }
if ($stops) { throw "Tab stops on $($stops.Count) icons" }
if ([Windows.Automation.AutomationProperties]::GetName($win.FindName("HelpBack")) -ne "Back to settings") { throw "the Back button (an arrow and Back) doesn't say where it goes" }
# questions draw in the theme and answer as a message box did: the button picked; Esc and the X give the last one
$win.Left, $win.Top = -5000, -5000; $null = (New-Object Windows.Interop.WindowInteropHelper $win).EnsureHandle()  # an owner, off screen
$answer = [Action]{  # runs inside the question's ShowDialog: notes what it shows, then answers as a person would
    $d = @($win.OwnedWindows)[0]
    if (-not $d) { $script:seen = "no question open"; return }
    try {
        $buttons = @($d.Content.Children[1].Children)
        $script:seen = "$($d.Background)/$($d.Foreground) $($d.Content.Children[0].Text) $(($buttons | ForEach-Object { "$($_.Content)$(if ($_.IsDefault) { '*' })" }) -join '/')"
        if ($script:pick -eq "Esc") {
            $k = New-Object Windows.Input.KeyEventArgs ([Windows.Input.Keyboard]::PrimaryDevice, [Windows.PresentationSource]::FromVisual($d), 0, [Windows.Input.Key]::Escape)
            $k.RoutedEvent = [Windows.Input.Keyboard]::PreviewKeyDownEvent; $d.RaiseEvent($k)
        } elseif ($script:pick -eq "X") { $d.Close() }
        else {
            $b = $buttons | Where-Object { "$($_.Content)" -eq $script:pick }
            if ($b) { $b.RaiseEvent((New-Object Windows.RoutedEventArgs ([Windows.Controls.Primitives.ButtonBase]::ClickEvent))) } else { $script:seen += " (no $script:pick)" }
        }
        $script:seen += " open:$($d.IsVisible)"
    } finally { if ($d.IsVisible) { $d.Close() } }
}
function Answer($pick) { $script:pick, $script:seen = $pick, "never asked"; $null = $win.Dispatcher.BeginInvoke([Windows.Threading.DispatcherPriority]::ApplicationIdle, $answer) }
$theme = "$($win.Resources['T_Bg'])/$($win.Resources['T_Text'])"
$got = foreach ($c in @("Yes", "YesNo"), @("No", "YesNo"), @("Esc", "YesNoCancel"), @("X", "YesNo"), @("X", "OK")) {
    Answer $c[0]; $a = Ask "Sure?" $c[1]; "$($c[0]) -> $a = $script:seen" }
$expect = "Yes -> Yes = $theme Sure? Yes*/No open:False; No -> No = $theme Sure? Yes*/No open:False; " +
          "Esc -> Cancel = $theme Sure? Yes*/No/Cancel open:False; X -> No = $theme Sure? Yes*/No open:False; X -> OK = $theme Sure? OK* open:False"
if (($got -join "; ") -ne $expect) { throw "questions answered: $($got -join '; ')" }
$script:closed = $false; $win.Add_Closed({ $script:closed = $true })
Answer "Cancel"; $win.Close()  # unsaved words (above): Cancel keeps the window
if ($script:closed -or $script:seen -ne "$theme Save your words before closing? Yes*/No/Cancel open:False") { throw "closing: $script:seen, closed: $script:closed" }
# tooltips too (Windows draws them light): a color swatch's, in both themes
$tip = $win.FindName("captionColor").Children[0].ToolTip
$tips = foreach ($i in 1, 2) { Set-Theme (-not $script:dark); "$($tip.Content): $($tip.Background)/$($tip.Foreground)"; "White: $($win.Resources['T_Track'])/$($win.Resources['T_Text'])" }
if ($tips[0] -ne $tips[1] -or $tips[2] -ne $tips[3] -or $tips[0] -eq $tips[2]) { throw "tooltips (shown; wanted, per theme): $($tips -join '; ')" }
# and the text boxes' right-click menus: their items act on their own box, in the theme's colors in both themes
$words = $win.FindName("Words")
$items = foreach ($b in $words, $logBox) { (@($b.ContextMenu.Items) | ForEach-Object {
    "$($_.Header)$(if ($_.CommandTarget -ne $b) { '?' })$(if (-not $_.Style -or $_.Style -ne $win.Resources[[Windows.Controls.MenuItem]]) { '!' })" }) -join '/' }
if (($items -join '; ') -ne "Cut/Copy/Paste/Select All; Copy/Select All") { throw "menus: $($items -join '; ')" }
$m = $words.ContextMenu
$menus = foreach ($i in 1, 2) { Set-Theme (-not $script:dark); "$($m.Background)/$($m.Foreground)/$($m.Items[0].Foreground)"; "$($win.Resources['T_Card'])/$($win.Resources['T_Text'])/$($win.Resources['T_Text'])" }
if ($menus[0] -ne $menus[1] -or $menus[2] -ne $menus[3] -or $menus[0] -eq $menus[2]) { throw "menus (shown; wanted, per theme): $($menus -join '; ')" }
$words.Select(0, 0)
[Windows.Automation.Peers.UIElementAutomationPeer]::CreatePeerForElement($m.Items[3]).GetPattern("Invoke").Invoke()  # click Select All
$win.Dispatcher.Invoke([Action]{}, [Windows.Threading.DispatcherPriority]::Background)  # a menu item acts after the next render
if (-not $words.Text -or $words.SelectedText -ne $words.Text) { throw "menus: Select All selected '$($words.SelectedText)' of '$($words.Text)'" }
Set-Content "$PSScriptRoot\ok.txt" "ok"
'@))
    if ($installed) { $patches += , @('function Engine-Installed { (Test-Path -LiteralPath "audioWhisper\audioWhisper.exe", "audioWhisper\_internal") -notcontains $false }', 'function Engine-Installed { $true }') }
    foreach ($p in $patches) {
        if (-not $s.Contains($p[0])) { Fail "CaptionsApp.ps1 changed, update this test: $($p[0])" }
        $s = $s.Replace($p[0], $p[1])
    }
    [IO.File]::WriteAllText("$root\CaptionsApp.ps1", $s)
    $null = & powershell -NoProfile -STA -ExecutionPolicy Bypass -File "$root\CaptionsApp.ps1" 2>&1
    $what = if ($installed) { "installed" } else { "not installed" }
    if (Test-Path -LiteralPath "$root\fail.txt") { Fail "$what, startup: $(Get-Content -LiteralPath "$root\fail.txt" -Raw)" }
    if (Test-Path -LiteralPath "$root\.app-error.txt") { Fail "$what, handler: $(Get-Content -LiteralPath "$root\.app-error.txt" -Raw)" }
    if (-not (Test-Path -LiteralPath "$root\ok.txt")) { Fail "$what, the window didn't build" }
    if (Test-Path -LiteralPath "$root\.update-backup") { Fail "$what, the backup of a finished update stayed" }
    Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}
"app ok"
