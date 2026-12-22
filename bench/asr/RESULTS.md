# Cohere Transcribe 2 against the app's Whisper

Measured on 2026-12-22 with `asr-run.sh`, on one Windows 11 laptop (RTX 4060 Laptop, 8 GB). Three models heard the same
audio, after the engine's own loudness step:

- **Whisper**: large-v3-turbo as the Balanced profile runs it, inside the engine, with the arguments of a live line.
- **2B** and **Nano**: `cohere-transcribe-2.0` (2.35 GB) and `cohere-transcribe-2.0-nano` (0.53 GB), Q8_0 files on
  transcribe.cpp 0.6.0 with CUDA.

Nothing in the app changed.

## Recommendation

Keep Whisper as the default, and offer Cohere only for its own languages, as a choice, once a live test confirms the
gain. It can't replace Whisper: it covers 12 of the 29 spoken languages in the app, and it doesn't say which language
it heard, which Auto needs for translation.

- **Nano** passes the bar below: fewer errors on average, about half the model time and less graphics memory. For
  Japanese it is no better than Whisper, and it wrote nothing at all for two clearly spoken sentences.
- **The 2B** makes about half of Whisper's errors, Japanese included, and is usually a little faster. It needs about
  1.2 GB more graphics memory, so it misses the bar and fits only as an option for cards with memory to spare.

## The bar, set before the run

| Cohere has to have | 2B | Nano |
|---|---|---|
| a lower average error, by more than the 95% interval | yes | yes |
| no language clearly worse | yes: lower in all 14, clearly in 13 | yes: clearly lower in 6 (4 of the app's 12), no clear difference in 8 |
| no more text when nobody speaks | yes | yes |
| no longer delay | yes for the typical line; mixed for the slowest tenth | yes, apart from one line that looped |
| no more graphics memory | **no**: 2660 MiB against 1484 | yes: 907 MiB |

## Errors

50 clips a language from the FLEURS test sets (people reading Wikipedia sentences), with the language given. Percent of
words wrong, for Japanese, Korean and Chinese percent of characters. "Difference" is against Whisper, with a 95%
bootstrap interval over clips: an interval that holds 0 is no clear difference. The app doesn't offer Arabic or Greek.

| Language | Whisper | 2B | 2B difference | Nano | Nano difference |
|---|---|---|---|---|---|
| Arabic | 12.29 | 2.66 | -9.63 (-12.32 to -7.32) | 4.32 | -7.97 (-10.30 to -5.95) |
| German | 3.62 | 2.93 | -0.69 (-2.01 to +0.59) | 3.62 | +0.00 (-1.25 to +1.29) |
| Greek | 13.79 | 3.89 | -9.89 (-11.94 to -8.00) | 6.73 | -7.06 (-8.58 to -5.55) |
| English | 4.84 | 3.63 | -1.21 (-2.17 to -0.26) | 4.47 | -0.37 (-1.51 to +0.92) |
| Spanish | 3.15 | 2.15 | -1.00 (-1.75 to -0.38) | 2.76 | -0.38 (-1.24 to +0.50) |
| French | 6.77 | 2.80 | -3.97 (-5.77 to -2.44) | 4.71 | -2.06 (-3.68 to -0.50) |
| Italian | 3.37 | 1.15 | -2.22 (-3.19 to -1.30) | 2.07 | -1.30 (-2.24 to -0.40) |
| Japanese | 5.53 | 2.93 | -2.60 (-3.89 to -1.38) | 5.32 | -0.20 (-1.50 to +1.38) |
| Korean | 4.32 | 2.21 | -2.12 (-3.26 to -1.14) | 2.69 | -1.63 (-2.79 to -0.67) |
| Dutch | 7.46 | 4.62 | -2.84 (-4.46 to -1.36) | 6.13 | -1.33 (-3.00 to +0.29) |
| Polish | 7.00 | 2.71 | -4.29 (-5.86 to -2.78) | 7.79 | +0.79 (-0.92 to +2.73) |
| Portuguese | 4.41 | 2.57 | -1.85 (-2.96 to -0.89) | 5.14 | +0.72 (-1.09 to +3.55) |
| Vietnamese | 11.17 | 3.12 | -8.05 (-10.40 to -6.00) | 5.62 | -5.55 (-7.83 to -3.54) |
| Chinese | 10.31 | 7.16 | -3.15 (-4.31 to -2.07) | 9.45 | -0.86 (-1.77 to +0.06) |
| **average** | 7.00 | 3.18 | -3.82 (-4.23 to -3.43) | 5.06 | -1.94 (-2.36 to -1.52) |
| **average, the app's 12** | 6.00 | 3.16 | -2.83 (-3.23 to -2.45) | 4.98 | -1.02 (-1.44 to -0.57) |

Leaving out every clip with a digit in it, in case the models only write numbers differently, gives the same picture:
Whisper 6.25, 2B 2.68, Nano 4.27 on average, over 526 clips.

Shorter clips, the same averages. The cuts start where speech starts and can end inside a word, so one word (or
character) more or less at the end is free for every model. Where a cut ends in the reference is the middle of what the
three models' texts suggest. Going by Whisper's text alone, both leads shrink by a fifth to two fifths but stay clear
(at 2 s: 2B -5.49 (-7.28 to -3.87), Nano -3.23 (-4.95 to -1.54)).

| Audio | Language | Clips | Whisper | 2B | 2B difference | Nano | Nano difference |
|---|---|---|---|---|---|---|---|
| whole FLEURS clips | given | 700 | 7.00 | 3.18 | -3.82 (-4.23 to -3.43) | 5.06 | -1.94 (-2.36 to -1.52) |
| whole FLEURS clips | not given | 700 | 7.00 | 3.20 | -3.81 (-4.21 to -3.41) | 5.11 | -1.89 (-2.35 to -1.39) |
| FLEURS cut to about 2 s | given | 280 | 15.37 | 7.55 | -7.81 (-10.44 to -5.59) | 9.94 | -5.43 (-7.93 to -3.14) |
| FLEURS cut to about 2 s | not given | 280 | 15.86 | 7.36 | -8.50 (-11.33 to -6.10) | 9.68 | -6.17 (-8.89 to -3.74) |
| FLEURS cut to about 3.5 s | given | 278 | 10.07 | 5.25 | -4.82 (-6.24 to -3.50) | 6.96 | -3.11 (-4.41 to -1.84) |
| FLEURS cut to about 3.5 s | not given | 278 | 10.07 | 5.16 | -4.91 (-6.34 to -3.58) | 6.91 | -3.16 (-4.47 to -1.89) |
| FLEURS cut to about 5 s | given | 264 | 8.01 | 4.05 | -3.96 (-4.93 to -3.04) | 5.74 | -2.27 (-3.19 to -1.39) |
| FLEURS cut to about 5 s | not given | 264 | 8.01 | 4.08 | -3.93 (-4.91 to -3.01) | 5.71 | -2.30 (-3.24 to -1.40) |

The Japanese TV clips are harder, but **don't count them for Cohere**. They come from ReazonSpeech, a large public set
that is often used for training. Cohere doesn't name its training data, and the 2B repeats mistakes that are in the
reference text ("ジューうんどうだわ"). Both put one line in the reference's caption brackets (〈 〉), which nobody says aloud. So
they may have been trained on these clips. On all 40: Whisper 11.81, 2B 7.78, difference -4.03 (-8.71 to +0.50), Nano
56.04. Nano's figure comes from one 2.35 s clip where it wrote the same character 505 times, a line the app's own filter
drops. Without that clip: Whisper 11.56, 2B 7.52, Nano 10.00.

## Language not given

- On average neither Cohere model loses accuracy, on short clips either (the table above). The exception is Nano in
  Vietnamese, 7.15 instead of 5.62: it wrote nothing for one more sentence. They never say which language they heard.
- Whisper needs about 0.25 s more a line. It named the right language on all 700 whole FLEURS clips, but called 33 of the
  40 Japanese TV clips Korean, while still writing Japanese.

## Text when nobody speaks

Runs that wrote any text. "Filters" are the app's own, for made-up lines ("Thank you.", "ご視聴ありがとうございました").

| Model | Audio | Every clip | After the filters | Clips the voice detector lets through | Those, after the filters |
|---|---|---|---|---|---|
| Whisper | recorded pauses | 40/42 | 19/42 | 0/0 | 0/0 |
| Whisper | speech played backwards | 42/42 | 40/42 | 42/42 | 40/42 |
| Whisper | silence, noise, hum | 29/33 | 8/33 | 0/0 | 0/0 |
| Whisper | music (synthetic) | 24/24 | 0/24 | 3/3 | 0/3 |
| 2B | recorded pauses | 0/42 | 0/42 | 0/0 | 0/0 |
| 2B | speech played backwards | 23/42 | 23/42 | 23/42 | 23/42 |
| 2B | silence, noise, hum | 1/33 | 1/33 | 0/0 | 0/0 |
| 2B | music (synthetic) | 0/24 | 0/24 | 0/3 | 0/3 |
| Nano | recorded pauses | 0/42 | 0/42 | 0/0 | 0/0 |
| Nano | speech played backwards | 32/42 | 32/42 | 32/42 | 32/42 |
| Nano | silence, noise, hum | 3/33 | 3/33 | 0/0 | 0/0 |
| Nano | music (synthetic) | 0/24 | 0/24 | 0/3 | 0/3 |

With voice detection and the filters on, as the app ships, silence, noise and music stay clean with all three. The rest
is speech played backwards, a stand-in for babble the detector takes for speech: Cohere writes something less often, but
the 2B looped in 3 of those 42 runs, for 2.6 s each.

## Delay and memory

Time for the model alone, on 62 clips of 1.75 to 8.1 s, one second apart, in two rounds:

| Model | Round | Median ms | 90th percentile ms | Slowest ms | Clip by clip against Whisper, median ms | Slower on |
|---|---|---|---|---|---|---|
| Whisper | 1 | 326 | 380 | 411 | - | - |
| Whisper | 2 | 374 | 454 | 492 | - | - |
| 2B | 1 | 302 | 392 | 482 | -28 (-39 to +10) | 25 of 62 |
| 2B | 2 | 260 | 368 | 437 | -123 (-132 to -113) | 6 of 62 |
| Nano | 1 | 178 | 247 | 1528 | -146 (-165 to -134) | 1 of 62 |
| Nano | 2 | 170 | 253 | 1469 | -188 (-209 to -176) | 1 of 62 |

Whisper itself was slower in the second round, so read the two rounds as a range. The 2B was clearly faster only in the
second, and Nano in both.

The app waits 0.3 s after speech ends before it finishes a line, and starts Whisper 0.1 s in. So the caption itself
would gain less than the model does: about 0.02 to 0.11 s with the 2B, and 0.13 to 0.17 s with Nano. That is worked out
from the code and the medians, not measured. A line can also wait behind a draft that is still running, which isn't
counted.

Median by clip length, one clip straight after another, language given / not given, in ms:

| Seconds | Clips | Whisper | 2B | Nano |
|---|---|---|---|---|
| 0 to 2 | 122 | 276 / 512 | 181 / 168 | 90 / 86 |
| 2 to 3 | 170 | 288 / 531 | 199 / 186 | 99 / 97 |
| 3 to 4 | 285 | 318 / 566 | 241 / 226 | 120 / 116 |
| 4 to 6 | 307 | 352 / 601 | 283 / 265 | 141 / 136 |
| 6 to 10 | 243 | 395 / 650 | 344 / 325 | 173 / 165 |
| 10 to 15 | 304 | 452 / 719 | 410 / 386 | 213 / 204 |
| 15 to 99 | 131 | 524 / 817 | 493 / 472 | 262 / 250 |

| Model | Looped or cut off | Speech it wrote nothing for | Peak RAM MiB | Peak graphics memory MiB |
|---|---|---|---|---|
| Whisper | not recorded | 0/3248 | 3295 | 1484 |
| 2B | 3/3389 | 0/3248 | 934 | 2660 |
| Nano | 4/3389 | 3/3248 | 931 | 907 |

- **Lost lines:** Nano wrote nothing in 3 runs, for one Portuguese sentence of 13 s (language given and not) and one
  Vietnamese one of 9 s (not given). Whisper and the 2B wrote something for every clip. The Portuguese one is all of
  Nano's deficit in that language: without it, Whisper 4.46 and Nano 4.06.
- **Memory:** Whisper's two figures are for the whole engine. A Cohere program would run next to it, so what it needs
  comes on top, less what the engine saves by not loading Whisper. Nano's real saving is probably smaller than the table
  suggests.

## What adding it would take

- **Where:** the setting that already swaps the engine's Whisper for a small program on AMD and Intel cards
  (`whisper_vulkan`). Another small program could answer in the same format, only when the chosen language is one of the
  12. Whisper stays for every other language, for Auto, and as the fallback.
- **Around it:** a download with a pinned hash, the licence (Apache 2.0), a setting, and tests.
- **A limit on the length of an answer**, so a loop can't hold up the next line for 1.5 to 2.6 s.
- **Signing:** transcribe.cpp's Windows libraries are unsigned, and Smart App Control blocks them
  ([issue 331](https://github.com/handy-computer/transcribe.cpp/issues/331), open). The app would need its own signed
  build.
- **First, a live test** through the engine, with drafts and lines cut by the voice detector, counting lost lines as
  well. In the app the Japanese error rate is about 20.5% (`docs/details.md`), against 11.81% for Whisper on the whole
  TV clips here, so live cutting probably adds errors this test doesn't see.

## Limits

- With 50 clips a language, a small loss can go unseen: Nano could be up to 2.7 points worse in Polish and 3.6 in
  Portuguese.
- Read speech, one PC, one run. FLEURS is public too, so either maker may have trained on it.
- The music is synthetic, and no captions, translation or game shared the graphics card during the run.
- Not tested: AMD and Intel cards, smaller files than Q8_0, and Smart App Control, which is off on this PC.

The clips can serve a translation test as well: FLEURS has the same sentences in every language, and `mt/fleurs_mt.py`
already pairs them. The TV clips have Japanese text only.
