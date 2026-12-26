# Offline check: Show log > Copy hides the app folder (\, / or \\ between its parts, any case) and the Windows user name.
# Loads Hide-Personal from CaptionsApp.ps1 (nothing else runs). usage: powershell -File bench/test_log_privacy.ps1
$ast = [Management.Automation.Language.Parser]::ParseFile("$PSScriptRoot\..\CaptionsApp.ps1", [ref]$null, [ref]$null)
$fn = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Hide-Personal" }, $true)
$fakeRoot = "C:\Users\$env:USERNAME\OneDrive - Contoso\Desktop\private-captions-1.3.1"
Invoke-Expression $fn.Extent.Text.Replace('$PSScriptRoot', '$fakeRoot')
$u = $env:USERNAME
$in = "load C:\Users\$u\OneDrive - Contoso\Desktop\private-captions-1.3.1\.cache\whisper`n" +
      "File 'c:\\users\\$u\\onedrive - contoso\\desktop\\private-captions-1.3.1\\audioWhisper\\x.py'`n" +
      "cfg C:/Users/$u/OneDrive - Contoso/Desktop/private-captions-1.3.1/Profiles/lite.yaml`n" +
      "hf C:/Users/$u/.cache/huggingface ok"
$want = "load <app folder>\.cache\whisper`n" +
        "File '<app folder>\\audioWhisper\\x.py'`n" +
        "cfg <app folder>/Profiles/lite.yaml`n" +
        "hf C:/Users/<user>/.cache/huggingface ok"
$out = Hide-Personal $in
if ($out -ne $want) { "FAIL:`n$out"; exit 1 }
if ($out -match [regex]::Escape($u) -or $out -match "Contoso") { "FAIL: leaked"; exit 1 }
$out = Hide-Personal "Listening to all sound on: Headphones (Anna's AirPods)`r`nListening to the microphone: Anna's mic`r`nok"  # captions.ps1's lines
if ($out -ne "Listening to all sound on: <device>`r`nListening to the microphone: <device>`r`nok") { "FAIL device:`n$out"; exit 1 }
if ([IO.File]::ReadAllText("$PSScriptRoot\..\app\captions.ps1") -notmatch [regex]::Escape('"Listening to $((''all sound on'', ''the microphone'')[$flow]): $speakers"')) { "FAIL device: captions.ps1 words its line another way now"; exit 1 }
# the log file never holds what was said (Hide-Said, captions.ps1)
$ast = [Management.Automation.Language.Parser]::ParseFile("$PSScriptRoot\..\app\captions.ps1", [ref]$null, [ref]$null)
Invoke-Expression $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq "Hide-Said" }, $true).Extent.Text
$out = Hide-Said "ready`r`nTranscribe: secret words`r`nskipping... result:  {'text': 'secret'}`r`nTranscribe (OSC): secret`r`nTranscribe: `r`nok"
if ($out -ne "ready`r`nTranscribe: (text hidden)`r`nskipping... result: (text hidden)`r`nTranscribe (OSC): (text hidden)`r`nTranscribe: (text hidden)`r`nok") { "FAIL said:`n$out"; exit 1 }
# a said line the console wrapped at one space or at several stays one line, so its end is hidden too; a row with
# 40 blank cells after its text is a real line end
$con = $ast.Find({ param($n) $n -is [Management.Automation.Language.CommandAst] -and $n.Extent.Text -match '^Add-Type -Name Con ' }, $true)
Add-Type -Name Con -Namespace T -MemberDefinition ($con.CommandElements | Where-Object { $_.StringConstantType -eq "SingleQuotedHereString" }).Value
$end = " " * 40
$rows = [Collections.Generic.List[string]]@("Transcribe: ", "secret word   ", "here$end", "a status of ", "Transcribe: ", "more$end")
$out = Hide-Said ([T.Con]::Join($rows, $false))
if ($out -ne "Transcribe: (text hidden)`r`na status of Transcribe: (text hidden)") { "FAIL wrapped:`n$out"; exit 1 }
# the window starts inside a wrapped said line (its prefix scrolled above): that end is dropped, not shown
$out = Hide-Said ([T.Con]::Join([Collections.Generic.List[string]]@("secret word ", "here$end", "ok$end"), $true))
if ($out -ne "ok") { "FAIL top:`n$out"; exit 1 }
"log ok"
