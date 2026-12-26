# Tests and benchmarks

For working on the app. The download leaves `bench/` out, so it is never installed.

## Tests

Offline (no engine, graphics card or network), about 60 s in all. GitHub Actions runs them on each pull request and
each push to `main`, on Python 3.11 like the engine. Run them from the repository folder as listed in the runbook's
[Before any change](../docs/runbook.md#before-any-change).

- The plugin: `test_captions.py` (the roll-up never re-wraps a line), `test_translator.py` (a final reuses its
  draft's translation, lines show in order, an error never puts a caption in the log, an LFM2 file loads
  only after its hash check), `test_overlay.py` (the caption window and its style, off-screen; an error in it never
  quotes a caption), `test_runner.py` (Whisper on an AMD or Intel graphics card, against a fake `hushwhisper.exe`:
  the engine's own Whisper takes over when it doesn't start, fails, hangs or is too slow, and its log goes nowhere),
  `test_llama.py` (Japanese<->English translation on an AMD or Intel graphics card, against a fake `hushllama.exe`:
  the prompt it gets, NLLB for other languages and while it starts, and NLLB from then on when it doesn't start,
  fails, hangs or is too slow).
- The app: `test_app.ps1` (the window builds, Help draws the README), `test_a11y.ps1` (a screen reader hears each new status once),
  `test_compat.ps1` (graphics card, mode, browser and language picks, and each mode's model downloads, from local
  files), `test_exe.ps1` (`Hushsub Translate.exe`),
  `test_log_privacy.ps1` (the log hides what was said, and **Copy** in **Show log** hides the folder, user and device names),
  `test_install.ps1` (installing the engine, from a small local zip), `test_update.ps1` (updates), `test_zip.ps1`
  (installing from the ZIP).
- The bench: `test_judge.py` (`mt/judge.py` against a fake Claude API: what each request sends, each score lands on
  the right runner, refusals, cut-off answers and API errors). It needs `pip install anthropic==2.12.0`, no key.

## Benchmarks

These run the real engine (`audioWhisper/`) on test audio and write to `bench/out/` (`mt/`: `bench/mt/out/`). They
need `sh` (Git Bash) and Node.js. The test audio (`bench/test.raw`, `bench/clips/`) isn't in the repository: make some
with `english.py` or `fleurs.py`.

- `sh bench/bench.sh NAME:profile`: one mode's profile, scored for errors, delay and peak GPU memory. It runs
  `run.sh`, `feed.mjs` and `waitws.mjs`, puts `zz_bench_harness.py` in `Plugins/` for the run, and scores with
  `score.mjs` and `overlay.mjs`.
- `python bench/live_accuracy.py bench/out/NAME.jsonl`: how right the live line was, as the captions showed it. With
  `--words bench/out/english.words.json` (from `english.py`), also how long after each word is said it is on screen.
- `python bench/passes.py bench/out/NAME.display.jsonl`: where the Whisper time goes. How long each pass takes,
  alone on the graphics card or sharing it, how often a finished line's early pass waits on a draft, and how close
  the live line came to the finished text.
- `python bench/english.py`: English test audio from `english.txt`, read by the Windows voices.
- `sh bench/langs.sh`: recognition per language on FLEURS clips (`fleurs.py` fetches 12 per language), about 6 min a
  language. Run it again after a stop and it carries on where it stopped.
- `sh bench/asr/asr-run.sh NAME=model.gguf ...`: the app's Whisper against other speech recognizers that run on
  [transcribe.cpp](https://github.com/handy-computer/transcribe.cpp): errors on 50 FLEURS clips in each of 14
  languages, text written when nobody speaks, delay and memory. It fetches the clips by itself. Unpack
  transcribe.cpp's two wheels (`transcribe_cpp` and `transcribe_cpp_native_cu12`) into `bench/out/asr/py/` first.
  `python -I bench/asr/asr_eval.py check` tests its scoring offline. Results: [asr/RESULTS.md](asr/RESULTS.md).
- `sh bench/mt/mt-run.sh`: translation only, on the sentences in `mt/` (`mt/fleurs_mt.py` makes more).
- `python bench/mt/judge.py bench/mt/out/results.json`: the Claude API scores each runner's translations from 0 to
  100, blind, against the reference (or the source alone where a row has none), and writes `results-judged.json`.
  It sends only the test sentences, their references and the translations. It needs `pip install anthropic==2.12.0`
  and `ANTHROPIC_API_KEY`, and each run costs money: about $1-3 for 300 sentences and three runners.
- `node bench/osv.mjs`: known advisories in the engine's Python packages (sends only names and versions to OSV.dev).
