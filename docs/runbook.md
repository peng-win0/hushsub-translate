# Runbook

What to do for the jobs that come up while maintaining the app. What the app does is in the [README](../README.md),
and how it is built is in [details.md](details.md).

## Before any change

Run the offline tests and the lint. They are the same ones CI (the GitHub Actions workflow) runs on each pull request
and each push to `main`. They take about 60 s and need no engine, graphics card or network:

```
python bench/test_captions.py
python bench/test_translator.py
python bench/test_overlay.py
python bench/test_runner.py
python bench/test_llama.py
python bench/test_judge.py
powershell -NoProfile -ExecutionPolicy Bypass -File bench/test_log_privacy.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File bench/test_install.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File bench/test_update.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File bench/test_compat.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File bench/test_exe.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File bench/test_app.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File bench/test_a11y.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File bench/test_zip.ps1
ruff check Plugins bench
```

CI pins ruff 0.17.6. If you don't have it installed, `uvx ruff@0.17.6 check Plugins bench` runs that same version (it
downloads ruff the first time). `test_judge.py` needs `pip install anthropic==2.12.0`, as in CI; it talks to a fake
API, so it needs no key. The Python tests need `pip install numpy==1.26.4`.

Scripts must parse in Windows PowerShell 5.1 and be plain ASCII; CI checks both. The plugin runs on the engine's
Python 3.11.

## Release

1. Raise `version.txt` (`X.Y.Z`) in the commit that finishes the release, with the change in the subject line
   (`1.4.18: Fast mode never shows a line said before Stop`).
2. Push to `main` and wait for the Tests workflow to pass.
3. Tag that commit and push the tag with git: `git tag vX.Y.Z`, then `git push origin vX.Y.Z`. The Release files
   workflow (`.github/workflows/release.yml`) then checks that the tag matches `version.txt`, builds
   `hushsub-translate-X.Y.Z.zip` with the same files as the tag's source ZIP (which `.gitattributes` keeps free of
   `bench/`, `docs/` and the dev files), writes `SHA256SUMS`, signs a build record (an attestation) for the ZIP and
   adds the ZIP and `SHA256SUMS` to a draft release for the tag. If the release already exists, it adds them there.
   Make the tag with git, not on the release page: GitHub doesn't say whether a tag made there starts the workflow.
4. Once the workflow has passed, open the release (a draft, unless you made it earlier), add short notes and publish
   it. The app's updater still downloads the tag's source ZIP. The two files are for people who download by hand
   (the README's "Check your download").
5. Every copy with Update automatically on installs it the next time the app opens, or within a day if the app stays
   open (once no captions run). Before it replaces a file, the updater checks the version and that every script
   parses.

If `app/launcher.cs` changed, raise its `AssemblyVersion` too: the app rebuilds `Hushsub Translate.exe` only then.

## A bad release

- **For everyone:** publish a new, higher version with the fix or the previous code. The updater never goes back to a
  lower version, so deleting the release doesn't undo it for copies that already updated.
- **For one PC, now:**
  1. Turn off Update automatically and close the app.
  2. Download the previous release's source ZIP from GitHub.
  3. Copy what is inside its top folder over the app's folder, except `app\glossary.txt` and `app\fake-lines.txt`,
     which hold the user's own words. The engine, models and settings aren't in the ZIP, so they stay.

  Files the bad release added stay too; they do nothing unless the old code uses them. A good update keeps no backup:
  `.update-backup\` stays only after a failed one, whose files are already restored.

## A problem report

Report on GitHub (under Send feedback) fills the issue form with the version, graphics card, mode and settings. It
never includes captions, names or paths. Ask for Show log next: `.captions-log` has the engine's status lines, never
what was said. Most reports match one of the README's troubleshooting entries.

## A new engine or model

- **Engine:** change the mirrors, `$size` and `$sha256` (of the engine's ZIP) in `app/install.ps1`, and the size in
  `CaptionsApp.ps1` (a test compares the two). Then try each mode on a PC with an NVIDIA card and on one without.
  - Check that the plugin's hooks (`init`, `stt`, `stt_intermediate`, `stt_caption`, `streaming_caption_text`,
    `on_enable`, `on_disable`) still exist, and the profile keys that `app/captions.ps1` and `CaptionsApp.ps1` write.
  - Run `node bench/osv.mjs` (it sends only package names and versions to OSV.dev) and update the counts in
    `docs/details.md`, "Known issues in the engine's libraries".
- **A model:** change its entry (`File`, or `Url` for a single file, plus `Size` and `Sha`; for MiLMMT
  also `Raw` and `Peak`) at the top of `app/captions.ps1`. For LFM2, change
  `LFM2_REVISION` and every file's SHA-256 in `LFM2_SHA256`, in the plugin (only the files listed there are
  downloaded; each install checks its files again at its next start, as its `checked.txt` names the old commit). First, measure it against the current one
  with the kit in `bench/`.

## The GPU runners

Two small programs run models on AMD and Intel graphics cards with Vulkan: `hushwhisper.exe` runs Whisper
large-v3-turbo with whisper.cpp (source in `runner/`), and `hushllama.exe` runs the Japanese<->English translator
LFM2-350M-ENJP-MT with llama.cpp (source in `runner/llama/`). Each library brings its own copy of ggml, so each is its
own CMake project. The versions of whisper.cpp, llama.cpp and the Vulkan SDK are pinned in
`.github/workflows/runner.yml`.

- **A pull request** that changes `runner/` or that workflow builds both on GitHub's Windows runner, then checks which
  graphics card they would pick on PCs with two (`runner/test_pick_gpu.cpp`). The build also fails if
  either program imports any DLL other than the graphics driver's `vulkan-1.dll` and Windows' `KERNEL32.dll` and
  `ADVAPI32.dll`. That is why OpenMP is off: it would need `VCOMP140.DLL` from the Visual C++ runtime.
- **To publish a build,** push a new tag with git: `git tag runner-vN` (N one higher than the last), then
  `git push origin runner-vN`. The workflow builds both programs, signs a build record (an attestation) for them,
  checks that record, and puts both and their `SHA256SUMS` in a draft prerelease for the tag. Publish it as a
  prerelease. A prerelease is never the "latest" release, the one the app's updater reads.
- **The workflow never replaces a released file,** so a SHA-256 pinned to it stays valid. If a release for the tag
  already exists, or the check for one fails, the workflow fails. For a new build, push a new `runner-vN`.
- **The app takes one build:** `$runner` in `app/captions.ps1` names its address, size and SHA-256 (from the
  release's `SHA256SUMS`). After publishing a new build, change all three, then run the AMD/Intel mode once. The app
  checks its copy's size and SHA-256 at every Start and fetches the file again when either differs, so the new build
  replaces the old one, also when both have the same size. A model file is checked by size alone (hashing 0.9 GB takes
  seconds), so give a new version of one a new file name. `hushllama.exe` is not downloaded yet: the plugin uses it
  only when `plugin_translation_fast_model` is `lfm2_vulkan`, which no profile sets.

## A microphone test

Windows can change a microphone's sound before the app hears it. Before testing Listen to: Microphone, turn off the
mic's audio enhancements. On Windows 11:

1. Open Start > Settings > System > Sound and, under Input, select the microphone to see its properties.
2. If that page has an Audio enhancements drop-down, set it to Off. Microsoft describes this drop-down for
   [speakers and headphones](https://support.microsoft.com/en-us/windows/hardware/audio/fix-sound-or-audio-problems-in-windows);
   a microphone's page may not have it.
3. If it doesn't, go back to the Sound page and, under Advanced, select More sound settings. On the Recording tab,
   select the microphone, then Properties. On the Enhancements tab, check Disable all enhancements (or Disable all
   sound effects) and press OK. If that tab doesn't have it, uncheck Enable audio enhancements on the Advanced tab
   ([Microsoft's steps](https://support.microsoft.com/en-us/office/disable-audio-enhancements)).
4. Repeat for each microphone.

Windows 11 may also apply Voice Clarity, which cancels echo, suppresses background noise and reduces reverberation.
Microsoft had it on Surface devices, announced it for more people with
[Insider build 26040](https://blogs.windows.com/windows-insider/2024/01/26/announcing-windows-11-insider-preview-build-26040-canary-channel/)
in January 2024, and lists its expanded availability among the changes in
[Windows 11, version 24H2](https://techcommunity.microsoft.com/blog/windows-itpro-blog/windows-11-version-24h2-what%E2%80%99s-new-for-it-pros/4259108).
The build 26040 post says it is on by default, can be used by apps in Windows' call mode (the Communications signal
processing mode), and works for them when the device doesn't offer call-mode processing of its own.
Neither page says whether the steps above turn it off, and it hasn't been checked whether the engine opens the
microphone in that mode. So note the Windows version and how enhancements were set with each test's results.

## CI fails

Run the failing step's command locally (see above). If only CI fails, compare its Python (3.11) and PowerShell (5.1)
with yours. Dependabot opens a pull request each month for the pinned actions: merge it once its checks pass.

The Release files workflow also runs for a pull request that changes `release.yml`, `.gitattributes` or
`version.txt`, and stops before the upload. Dependabot's pull requests skip its signing steps, so a new
`actions/attest` version first signs in your own next pull request that changes one of those files, or else at the
next tag.
