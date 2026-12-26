# Speech recognizers side by side: the app's Whisper (inside the engine, zz_asr_eval.py) against a GGUF model on
# transcribe.cpp. Same samples, same jobs in the same order, one normalizer for all. asr-run.sh runs the steps:
#   python -I asr_eval.py clips ROOT OUT            FLEURS clips (fleurs.py), Japanese TV clips, pauses, noise, music
#   python -I asr_eval.py run ROOT OUT NAME GGUF    one model over jobs.json, on the audio the engine prepared
#   python -I asr_eval.py score OUT BASE NAME...    tables: error rates with bootstrap intervals, delay, silence
#   python -I asr_eval.py check                     the self-check (no model, no audio, no network)
# ROOT = the project folder with the engine; OUT = the results folder. Python 3.11+ with numpy (clips: also torch).
import ctypes
import json
import os
import re
import subprocess
import sys
import time
import types
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
LANGS = {"ar_eg": "ar", "de_de": "de", "el_gr": "el", "en_us": "en", "es_419": "es", "fr_fr": "fr", "it_it": "it",
         "ja_jp": "ja", "ko_kr": "ko", "nl_nl": "nl", "pl_pl": "pl", "pt_br": "pt", "vi_vn": "vi", "cmn_hans_cn": "zh"}
CHARS = {"ja", "ko", "zh"}  # scored per character, the others per word
NOT_IN_APP = {"ar", "el"}  # languages the app does not offer as spoken language
IN_APP = "average, the app's 12"
N, SUB = 50, 20  # clips a language; of those, the ones also cut short
CUTS = {"c2": 2.0, "c3": 3.5, "c5": 5.0}  # seconds, each moved by up to 0.4 s to end at the quietest moment
VAD_GATE = 0.25  # vad_confidence_threshold in the app's profiles
SR = 16000


# --- clips ------------------------------------------------------------------------------------------------------

def vad_probs(root, x):
    """The app's voice detector (Silero, 512-sample frames) over float32 samples, from a fresh state."""
    import torch
    torch.set_num_threads(1)
    if not hasattr(vad_probs, "m"):
        vad_probs.m = torch.jit.load(os.path.join(root, ".cache", "silero-vad-v5", "snakers4_silero-vad_master", "src",
                                                  "silero_vad", "data", "silero_vad.jit"))
    vad_probs.m.reset_states()
    with torch.no_grad():
        return [vad_probs.m(torch.from_numpy(x[i:i + 512]), SR).item() for i in range(0, len(x) - 511, 512)]


def language(args):
    """One language: its clips, the short cuts from where speech starts, real pauses joined to one clip, and speech
    played backwards (it passes the voice detector, but nobody says a word)."""
    root, out, cfg, code = args
    import importlib.util

    import numpy as np
    spec = importlib.util.spec_from_file_location("fleurs", os.path.join(HERE, "..", "fleurs.py"))
    fleurs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fleurs)
    fleurs.FFMPEG = os.path.join(root, "toolchain", "ffmpeg", "bin", "ffmpeg.exe")
    base = os.path.join(out, "fleurs", code)
    if not os.path.exists(base + ".ends.json"):
        for attempt in range(6):
            try:
                pcm, refs, ends = fleurs.fetch(cfg, N)
                break
            except Exception as e:  # a stalled download starts over
                print(f"{cfg}: try {attempt + 1} failed: {e}", flush=True)
        else:
            sys.exit(f"{cfg}: no clips")
        os.makedirs(os.path.dirname(base), exist_ok=True)
        with open(base + ".raw", "wb") as f:
            f.write(pcm)
        with open(base + ".refs.json", "w", encoding="utf-8") as f:
            json.dump(refs, f, ensure_ascii=False, indent=1)
        with open(base + ".ends.json", "w") as f:  # last: this language is complete
            json.dump(ends, f)
    pcm = np.fromfile(base + ".raw", np.int16)
    refs, ends = (json.load(open(base + e, encoding="utf-8")) for e in (".refs.json", ".ends.json"))
    assert len(refs) == len(ends) == N, (code, len(refs))
    clips, pauses, start = [], [], int(fleurs.LEAD * SR)
    for i, (ref, end) in enumerate(zip(refs, ends)):
        x = pcm[start:end * SR // 1000]
        start = end * SR // 1000 + int(fleurs.GAP * SR)
        clips.append({"id": f"{code}{i:02d}", "set": "fleurs", "lang": code, "ref": ref["text"], "pcm": x})
        if i < SUB:
            p = vad_probs(root, x.astype(np.float32) / 32768)
            on = next((k for k, v in enumerate(p) if v >= 0.5), 0)
            at = max(0, on * 512 - 1600)
            loud = np.convolve(x.astype(np.float64) ** 2, np.ones(800), "same")
            for tag, sec in CUTS.items():
                lo, hi = (at + int((sec + d) * SR) for d in (-0.4, 0.4))
                if hi < len(x):  # else the whole clip is about that short already
                    clips.append({"id": f"{code}{i:02d}{tag}", "set": "cut", "lang": code, "ref": ref["text"],
                                  "pcm": x[at:lo + int(np.argmin(loud[lo:hi]))]})
            run = 0
            for k, v in enumerate([*p, 1.0]):  # pauses of 0.4 s or more, a frame off each end
                if v < 0.1:
                    run += 1
                    continue
                if run * 512 >= 0.4 * SR:
                    pauses.append(x[(k - run + 1) * 512:(k - 1) * 512])
                run = 0
    room = np.concatenate(sorted(pauses, key=len)[::-1][:12])[:8 * SR]
    clips.append({"id": f"room-{code}", "set": "quiet", "lang": "", "ref": "", "pcm": room})
    clips.append({"id": f"back-{code}", "set": "quiet", "lang": "", "ref": "", "pcm": clips[0]["pcm"][:8 * SR][::-1]})
    print(f"{code}: {len(refs)} clips, {len(room) / SR:.1f} s of pauses", flush=True)
    return clips


def noise_and_music(np):
    """Silence, noise, mains hum and simple synthetic music, no speech in any of them."""
    rng = np.random.default_rng(7)
    t = np.arange(10 * SR) / SR

    def level(x, db):
        return x * 10 ** (db / 20) / np.sqrt(np.mean(x ** 2))

    def colored(power):
        f = np.fft.rfft(rng.standard_normal(len(t)))
        return np.fft.irfft(f / np.maximum(np.arange(len(f)), 20) ** power, len(t))

    made = {"silence": np.zeros(len(t))}
    for name, power in (("white", 0), ("pink", 0.5), ("brown", 1)):
        for db in (-65, -50, -35):
            made[f"{name}{db}"] = level(colored(power), db)
    made["hum-45"] = level(sum(np.sin(2 * np.pi * 50 * k * t) / k for k in (1, 2, 3, 5)) + colored(0.5) / 4, -45)
    for i in range(8):  # chords and a melody on decaying notes, half of them with drums
        x, beat, root = np.zeros(len(t)), 60 / rng.integers(70, 150), 110 * 2 ** (rng.integers(0, 12) / 12)
        scale = [0, 2, 3, 5, 7, 8, 10, 12] if i % 2 else [0, 2, 4, 5, 7, 9, 11, 12]
        for b in range(int(10 / beat)):
            s = int(b * beat * SR)
            u = t[:len(t) - s]
            deg = rng.integers(0, 5)
            notes = [(scale[(deg + k) % 7] + 12 * ((deg + k) // 7), 0.5, 1.5) for k in (0, 2, 4)] if b % 4 == 0 else []
            for semi, amp, decay in [*notes, (scale[rng.integers(0, 8)] + 12, 0.8, 4)]:
                f0 = root * 2 ** (semi / 12)
                x[s:] += amp * np.exp(-decay * u) * sum(np.sin(2 * np.pi * f0 * h * u) / h ** 1.5 for h in range(1, 7))
            if i >= 4:
                hit = np.exp(-18 * u) * (np.sin(2 * np.pi * 55 * u) * 2 if b % 2 == 0 else rng.standard_normal(len(u)))
                x[s:] += hit
        made[f"music{i}"] = level(x, -20)
    return {k: np.clip(np.round(v * 32767), -32768, 32767).astype(np.int16) for k, v in made.items()}


def clips(root, out):
    from concurrent.futures import ProcessPoolExecutor

    import numpy as np
    with ProcessPoolExecutor(3) as pool:
        every = [c for part in pool.map(language, [(root, out, *kv) for kv in LANGS.items()]) for c in part]
    tv = os.path.join(root, "bench", "clips")
    if os.path.exists(os.path.join(tv, "refs.json")):  # harder than read speech; not in the repository
        ffmpeg = os.path.join(root, "toolchain", "ffmpeg", "bin", "ffmpeg.exe")
        for i, r in enumerate(json.load(open(os.path.join(tv, "refs.json"), encoding="utf-8"))):
            raw = subprocess.run([ffmpeg, "-v", "error", "-i", os.path.join(tv, r["file"]), "-f", "s16le", "-ac", "1",
                                  "-ar", str(SR), "pipe:1"], capture_output=True, check=True).stdout
            every.append({"id": f"tv{i:02d}", "set": "tv", "lang": "ja", "ref": r["text"], "pcm": np.frombuffer(raw, np.int16)})
    every += [{"id": k, "set": "quiet", "lang": "", "ref": "", "pcm": v} for k, v in noise_and_music(np).items()]
    at = 0
    with open(os.path.join(out, "clips.raw"), "wb") as f:
        for c in every:
            x = c.pop("pcm")
            c.update(at=at, n=len(x), s=round(len(x) / SR, 2))
            if c["set"] == "quiet":
                c["vad"] = round(max(vad_probs(root, x.astype(np.float32) / 32768)), 3)
            f.write(x.tobytes())
            at += len(x)
    with open(os.path.join(out, "clips.json"), "w", encoding="utf-8") as f:
        json.dump(every, f, ensure_ascii=False, indent=0)
    jobs = make_jobs(every)
    with open(os.path.join(out, "jobs.json"), "w") as f:
        json.dump(jobs, f)
    print(f"{len(every)} clips, {at / SR / 60:.0f} min of audio, {len(jobs)} jobs", flush=True)


def make_jobs(every):
    """[job, clip id, language or None]. "delay" jobs come first and again last, 1 s apart, like lines in live use:
    if the two disagree, something else was using the graphics card."""
    short = [c for c in every if c["set"] in ("fleurs", "tv") and 1 <= c["s"] <= 10]
    per = {}
    for c in sorted(short, key=lambda c: c["s"]):
        per.setdefault((c["set"], c["lang"]), []).append(c["id"])
    delay = [i for (kind, _), ids in per.items() for i in ids[:20 if kind == "tv" else 3]]
    jobs = [["delay", i, lang_of(every, i)] for i in delay]
    jobs += [["given", c["id"], c["lang"]] for c in every if c["set"] != "quiet"]
    jobs += [["auto", c["id"], None] for c in every if c["set"] != "quiet"]
    jobs += [["quiet", c["id"], lang] for c in every if c["set"] == "quiet" for lang in ("en", "ja", None)]
    return jobs + [["delay2", i, lang_of(every, i)] for i in delay]


def lang_of(every, cid):
    return next(c["lang"] for c in every if c["id"] == cid)


# --- one model --------------------------------------------------------------------------------------------------

def ram_peak():
    """This process's peak working set and peak committed memory, in MiB."""
    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [(f"m{i}", ctypes.c_size_t) for i in range(8)]
    c = Counters()
    c.cb = ctypes.sizeof(c)
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
    if not k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb):
        raise ctypes.WinError()
    return c.m0 >> 20, c.m7 >> 20


def run_jobs(out, name, transcribe, say=print):
    """transcribe(float32 samples, language or None) -> (text, language it reports, True if it was cut off)."""
    import numpy as np
    with open(os.path.join(out, "prep.json")) as f:  # the engine's loudness and silence steps, applied to every clip
        prep = json.load(f)
    with open(os.path.join(out, "jobs.json")) as f:
        jobs = json.load(f)
    pcm = np.fromfile(os.path.join(out, "prep.raw"), np.int16)

    def samples(cid):
        at, n = prep[cid]
        return pcm[at:at + n].astype(np.float32) / 32768.0
    for _ in range(4):
        transcribe(samples(jobs[0][1]), jobs[0][2])
    rows = []
    for kind, cid, lang in jobs:
        x = samples(cid)
        if kind.startswith("delay"):
            time.sleep(1)
        t = time.perf_counter()
        text, heard, cut = transcribe(x, lang)
        rows.append({"job": kind, "clip": cid, "lang": lang, "ms": round(1000 * (time.perf_counter() - t), 1),
                     "text": text, "heard": heard, "cut": cut})
        if len(rows) % 200 == 0:
            say(f"{len(rows)}/{len(jobs)}")
    first, last = (sorted(r["ms"] for r in rows if r["job"] == j) or [1] for j in ("delay", "delay2"))
    steady = 0.8 < last[len(last) // 2] / first[len(first) // 2] < 1.25  # else something else was using the graphics card
    with open(os.path.join(out, name + ".rows.json"), "w", encoding="utf-8") as f:
        json.dump({"steady": steady, "ram": ram_peak(), "rows": rows}, f, ensure_ascii=False, indent=0)


def run(root, out, name, gguf):
    lib = os.path.join(root, "audioWhisper", "_internal", "torch", "lib")  # the engine's own CUDA 12 libraries
    os.add_dll_directory(lib)
    for dll in ("cudart64_12.dll", "cublasLt64_12.dll", "cublas64_12.dll"):
        ctypes.CDLL(os.path.join(lib, dll))
    sys.path.insert(0, os.path.join(out, "py"))
    import transcribe_cpp as tc
    t = time.perf_counter()
    model = tc.Model(gguf, backend=os.environ.get("ASR_BACKEND", "cuda"))
    session = model.session()
    print(f"{name}: {model.device.description} ({model.backend}), loaded in {time.perf_counter() - t:.1f} s", flush=True)

    def transcribe(x, lang):
        try:
            r, cut = session.run(x, language=lang, timestamps="none"), False
        except tc.OutputTruncated as e:  # it looped or ran to its token limit: what it wrote so far still counts
            r, cut = e.partial_result, True
        return r.text, r.language or None, cut
    run_jobs(out, name, transcribe, lambda s: print(f"{name}: {s}", flush=True))
    print(f"{name}: DONE", flush=True)


# --- scoring ----------------------------------------------------------------------------------------------------

def simplified(s):
    """Traditional to simplified characters (Windows' own table): Whisper writes either, FLEURS has simplified."""
    if not s:
        return s
    b = ctypes.create_unicode_buffer(4 * len(s) + 1)
    n = ctypes.windll.kernel32.LCMapStringEx("zh-CN", 0x02000000, s, len(s), b, len(b), None, None, 0)
    return b[:n]


def norm(s, lang):
    """The units to compare: characters for ja, ko and zh, words for the rest. No case, punctuation, symbols, Arabic
    vowel marks or digit grouping, and every script's digits as 0-9."""
    s = unicodedata.normalize("NFKC", s or "").lower()
    if lang == "zh":
        s = simplified(s)
    s = re.sub(r"(?<=\d)[., '\u2019](?=\d{3}(?!\d))", "", s)
    o = []
    for c in s:
        k = unicodedata.category(c)
        if k == "Nd":
            o.append(str(unicodedata.digit(c)))
        elif k[0] in "PSZ" or k == "Cc":
            o.append(" ")
        elif k not in ("Mn", "Cf") and c != "\u0640":
            o.append(c)
    words = "".join(o).split()
    return list("".join(words)) if lang in CHARS else words


def distances(a, b):
    """Edits (insert, delete, replace) that turn a into each start of b: nothing, b[:1], b[:2] ... all of b."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row


def distance(a, b):
    return distances(a, b)[-1]


def spoken_part(ref, texts):
    """How much of the reference a cut clip holds: the start of it that fits each text best (the longest on a tie), and
    of those lengths the middle one. One length for all models, so leaving words out still counts as errors."""
    fit = [min(range(len(ref) + 1), key=lambda j, d=distances(t, ref): (d[j], -j)) for t in texts]
    return sorted(fit)[len(fit) // 2]


def intervals(np, base, other, size, rounds=10000, seed=1):
    """base, other: {language: errors per clip}, size: {language: reference units per clip}. Error rates in %, and the
    difference other - base with its 95% bootstrap interval (whole clips drawn again, both models on the same draw),
    for each language, for the plain average over the languages, and for the average over those the app offers."""
    rng = np.random.default_rng(seed)
    res, drawn = {}, {}
    for lang in size:
        a, b, n = (np.asarray(d[lang], float) for d in (base, other, size))
        i = rng.integers(0, len(n), (rounds, len(n)))
        diff = drawn[lang] = 100 * (b[i].sum(1) - a[i].sum(1)) / n[i].sum(1)
        res[lang] = (100 * a.sum() / n.sum(), 100 * b.sum() / n.sum(), *np.percentile(diff, [2.5, 97.5]))
    for name, group in (("average", list(size)), (IN_APP, [g for g in size if g not in NOT_IN_APP])):
        res[name] = (*(sum(res[g][k] for g in group) / len(group) for k in (0, 1)),
                     *np.percentile(sum(drawn[g] for g in group) / len(group), [2.5, 97.5]))
    return res


def against(np, base, other, rounds=10000, seed=1):
    """How many ms more other takes than base on the same clips: the median, its 95% bootstrap interval, and on how many
    clips it is slower."""
    d = np.asarray(other, float) - np.asarray(base, float)
    i = np.random.default_rng(seed).integers(0, len(d), (rounds, len(d)))
    return (np.median(d), *np.percentile(np.median(d[i], axis=1), [2.5, 97.5]), int((d > 0).sum()))


def app_shows():
    """text -> True if the app would show it: the plugin's own filters for made-up lines, as update_label uses them."""
    import importlib.util
    sys.modules.setdefault("Plugins", types.SimpleNamespace(Base=object))
    spec = importlib.util.spec_from_file_location("sdp", os.path.join(HERE, "..", "..", "Plugins", "subtitle_display_plugin.py"))
    p = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(p)

    def shows(text):
        s = p.strip_outro(text)
        return bool(s.strip()) and bool(p.sound_tag(s) or not (p.is_filler(s) or p.is_char_loop(s) or p.is_fake(s)))
    return shows


def score(out, base, *others):
    import numpy as np
    with open(os.path.join(out, "clips.json"), encoding="utf-8") as f:
        info = {c["id"]: c for c in json.load(f)}
    data = {}
    for name in (base, *others):
        with open(os.path.join(out, name + ".rows.json"), encoding="utf-8") as f:
            data[name] = json.load(f)
    key = {name: {(r["job"], r["clip"], r["lang"]): r for r in d["rows"]} for name, d in data.items()}
    assert all(k.keys() == key[base].keys() for k in key.values()), "the models ran different jobs"

    refs = {i: norm(c["ref"], c["lang"]) for i, c in info.items()}
    whole = dict(refs)
    for i, c in info.items():
        if c["set"] == "cut":
            refs[i] = refs[i][:spoken_part(refs[i], [norm(k["given", i, c["lang"]]["text"], c["lang"]) for k in key.values()])]

    def errors(name, job, ids, auto=False):
        e = {}
        for i in ids:
            lang = info[i]["lang"]
            r = key[name][job, i, None if auto else lang]
            d, n = distances(norm(r["text"], lang), whole[i]), len(refs[i])
            # a cut can end inside a word: one more or one less at the end is free, for every model
            e.setdefault(lang, []).append(min(d[max(0, n - 1):n + 2]) if info[i]["set"] == "cut" else d[n])
        return e

    def sizes(ids):
        n = {}
        for i in ids:
            n.setdefault(info[i]["lang"], []).append(len(refs[i]))
        return n

    def table(title, ids, job="given", auto=False):
        print(f"\n### {title}\n\n| Language | Clips | {base} | " + " | ".join(f"{o} | {o} difference (95% interval)" for o in others)
              + " |\n|---|---|---|" + "---|---|" * len(others))
        n = sizes(ids)
        res = {o: intervals(np, errors(base, job, ids, auto), errors(o, job, ids, auto), n) for o in others}
        for lang in [*sorted(n), "average", IN_APP] if len(n) > 1 else n:
            cells = [f"{b:.2f} | {b - a:+.2f} ({lo:+.2f} to {hi:+.2f})" for a, b, lo, hi in (res[o][lang] for o in others)]
            count = sum(len(v) for g, v in n.items() if g == lang or lang == "average" or lang == IN_APP and g not in NOT_IN_APP)
            print(f"| {lang} | {count} | {res[others[0]][lang][0]:.2f} | "
                  + " | ".join(cells) + " |")

    fl = [i for i, c in info.items() if c["set"] == "fleurs"]
    table("Error rate in %, language given", fl)
    digit = re.compile(r"\d")
    plain = [i for i in fl if not any(digit.search(unicodedata.normalize("NFKC", t)) for t in
                                      [info[i]["ref"], *(key[m]["given", i, info[i]["lang"]]["text"] for m in key)])]
    table("The same, only clips with no digits in the reference or any output", plain)
    tv = [i for i, c in info.items() if c["set"] == "tv"]
    if tv:
        table("Japanese TV clips", tv)
    table("Language not given", fl, "auto", True)

    lengths = [("whole FLEURS clips", fl)]
    lengths += [(f"FLEURS cut to about {sec:g} s", [i for i, c in info.items() if c["set"] == "cut" and i.endswith(tag)])
                for tag, sec in CUTS.items()]
    lengths += [(f"Japanese TV, {label}", [i for i in tv if lo <= info[i]["s"] < hi]) for label, lo, hi in
                (("under 3 s", 0, 3), ("3 to 4 s", 3, 4), ("4 s or more", 4, 99))]
    lengths = [(label, [i for i in ids if refs[i]]) for label, ids in lengths]
    print("\n### By clip length: average error rate in %\n\n| Audio | Language | Clips | " + base + " | "
          + " | ".join(f"{o} | {o} difference (95% interval)" for o in others) + " |\n|---|---|---|---|" + "---|---|" * len(others))
    for label, ids in lengths:
        for auto in (False, True) if ids else ():
            job, n = "auto" if auto else "given", sizes(ids)
            res = [intervals(np, errors(base, job, ids, auto), errors(o, job, ids, auto), n)["average"] for o in others]
            print(f"| {label} | {'not given' if auto else 'given'} | {len(ids)} | {res[0][0]:.2f} | "
                  + " | ".join(f"{b:.2f} | {b - a:+.2f} ({lo:+.2f} to {hi:+.2f})" for a, b, lo, hi in res) + " |")

    print("\n### Language not given: how often it goes wrong\n\n| Model | Audio | Clips | Names the wrong language | "
          "Text at least half different from the one with the language given |\n|---|---|---|---|---|")
    for name in key:
        for label, ids in lengths:
            if not ids:
                continue
            auto = [key[name]["auto", i, None] for i in ids]
            wrong = sum(r["heard"] != info[r["clip"]]["lang"] for r in auto) if any(r["heard"] for r in auto) else None
            far = 0
            for r in auto:
                a, b = ("".join(norm(t, "ja")) for t in (key[name]["given", r["clip"], info[r["clip"]]["lang"]]["text"], r["text"]))
                far += distance(a, b) >= 0.5 * max(1, len(a))
            print(f"| {name} | {label} | {len(ids)} | {'never says' if wrong is None else wrong} | {far} |")

    quiet = [i for i, c in info.items() if c["set"] == "quiet"]
    kinds = {"music": "music (synthetic)", "room": "recorded pauses", "back": "speech played backwards"}
    group = {i: next((v for k, v in kinds.items() if i.startswith(k)), "silence, noise, hum") for i in quiet}
    shows = app_shows()
    print(f"\n### Text written when nobody speaks (runs with any text / runs)\n\n| Model | Audio | Every clip | "
          f"Still shown after the app's filters for made-up lines | Only clips the voice detector lets through (over {VAD_GATE}) "
          "| Those, after the filters |\n|---|---|---|---|---|---|")
    for name in key:
        for g in dict.fromkeys(group.values()):
            rows = [r for (j, i, _), r in key[name].items() if j == "quiet" and group[i] == g]
            on = [r for r in rows if info[r["clip"]]["vad"] >= VAD_GATE]
            print(f"| {name} | {g} | " + " | ".join(f"{sum(map(f, (r['text'] for r in part)))}/{len(part)}" for part in (rows, on)
                                                   for f in (lambda t: bool(norm(t, "")), lambda t: bool(norm(t, "")) and shows(t))) + " |")

    print("\n### Delay: one finished line, clips of 1 to 10 s, 1 s apart\n\n| Model | Round | Median ms | 90th percentile ms | "
          f"Slowest ms | Clip by clip against {base}, median ms (95% interval) | Slower on |\n|---|---|---|---|---|---|---|")
    for name in key:
        for n, job in enumerate(("delay", "delay2"), 1):
            a, b = ([r["ms"] for k, r in key[m].items() if k[0] == job] for m in (base, name))
            assert [k for k in key[base] if k[0] == job] == [k for k in key[name] if k[0] == job], "another order of clips"
            d, lo, hi, slower = against(np, a, b)
            print(f"| {name} | {n} | {np.median(b):.0f} | {np.percentile(b, 90):.0f} | {max(b):.0f} | "
                  + ("- | - |" if name == base else f"{d:+.0f} ({lo:+.0f} to {hi:+.0f}) | {slower} of {len(b)} |"))
    print("\n### Loops, lost lines and RAM, all jobs\n\n| Model | Looped or cut off | Speech it wrote nothing for | Peak RAM MiB |"
          "\n|---|---|---|---|")
    for name, d in data.items():
        speech = [r["text"] for r in d["rows"] if info[r["clip"]]["ref"]]
        cut = "not recorded" if name == base else f"{sum(r['cut'] for r in d['rows'])}/{len(d['rows'])}"  # the engine doesn't say
        print(f"| {name} | {cut} | {sum(not t.strip() for t in speech)}/{len(speech)} | {d['ram'][0]} |")
    print("\n### Time by clip length, one clip after another: median ms with the language given / not given\n\n| Seconds | Clips | "
          + " | ".join(data) + " |\n|---|---|" + "---|" * len(data))
    for lo, hi in ((0, 2), (2, 3), (3, 4), (4, 6), (6, 10), (10, 15), (15, 99)):
        ids = [i for i, c in info.items() if c["set"] != "quiet" and lo <= c["s"] < hi]
        if ids:
            print(f"| {lo} to {hi} | {len(ids)} | " + " | ".join(" / ".join(
                f"{np.median([k[job, i, info[i]['lang'] if job == 'given' else None]['ms'] for i in ids]):.0f}" for job in ("given", "auto"))
                for k in key.values()) + " |")
    with open(os.path.join(out, "quiet.txt"), "w", encoding="utf-8") as f:  # what was written, to read by eye
        for name in key:
            f.writelines(f"{name}\t{i}\t{lang}\tvad {info[i]['vad']}\t{r['ms']:.0f} ms\t{r['text'][:150]!r}\n"
                         for (j, i, lang), r in key[name].items() if j == "quiet" and r["text"].strip())


# --- self-check -------------------------------------------------------------------------------------------------

def check():
    import tempfile

    import numpy as np
    assert norm("L\u2019\u00e9t\u00e9, c'est 10.000 \u20ac!", "fr") == ["l", "\u00e9t\u00e9", "c", "est", "10000"]
    assert norm("3.5 and 1,234,567", "en") == ["3", "5", "and", "1234567"]
    assert norm("\u0645\u064f\u062f\u0651\u0640 \u0662\u0660", "ar") == ["\u0645\u062f", "20"]  # vowel marks, tatweel, digits
    assert norm("\uff11\uff10\u4eba\u3001 \u3067\u3059\u3002", "ja") == ["1", "0", "\u4eba", "\u3067", "\u3059"]
    assert norm("\u8cc7\u8a0a", "zh") == norm("\u8d44\u8baf", "zh") != norm("\u8cc7\u8a0a", "ja")
    assert distance("kitten", "sitting") == 3 and distance([], ["a", "b"]) == 2 and distance(["a"], []) == 1
    assert distances("ab", "abcd") == [2, 1, 0, 1, 2] and distances([], "ab") == [0, 1, 2]
    # a cut clip holds the start that most models heard; the one that wrote nothing is charged for all of it
    assert spoken_part(list("abcdef"), [list("abc"), [], list("abx")]) == 3 and spoken_part(list("ab"), [[], [], ["a"]]) == 0
    # a model that is better on every clip of one language and equal on the other
    size = {"a": [10] * 50, "b": [10] * 50}
    r = intervals(np, {"a": [2] * 50, "b": [1] * 50}, {"a": [1] * 50, "b": [1] * 50}, size)
    assert np.allclose(r["a"], (20, 10, -10, -10)) and np.allclose(r["average"], (15, 10, -5, -5)), r
    r = intervals(np, {"ja": [2] * 50, "ar": [9] * 50}, {"ja": [1] * 50, "ar": [1] * 50}, {"ja": [10] * 50, "ar": [10] * 50})
    assert np.allclose(r[IN_APP], (20, 10, -10, -10)) and np.allclose(r["average"], (55, 10, -45, -45)), r  # ar is not in the app
    assert against(np, [300] * 9, [200] * 8 + [900]) == (-100, -100, -100, 1)
    shows = app_shows()
    assert shows("Good morning.") and not any(map(shows, ("", "Thank you for watching this video!", "\u3042\u3042\u3042", "\u9854" * 9)))
    rng = np.random.default_rng(3)  # the same model twice, with noise: the interval holds 0
    a, b = rng.integers(0, 5, 50), rng.integers(0, 5, 50)
    lo, hi = intervals(np, {"a": a}, {"a": b}, {"a": [10] * 50})["average"][2:]
    assert lo < 0 < hi, (lo, hi)
    made = noise_and_music(np)
    assert len(made) == 19 and not made["silence"].any() and all(len(v) == 10 * SR for v in made.values())
    assert abs(20 * np.log10(np.sqrt(np.mean((made["pink-50"] / 32767.0) ** 2))) + 50) < 1
    every = [{"id": f"en{i:02d}", "set": "fleurs", "lang": "en", "s": 5 + i} for i in range(N)]
    every += [{"id": "en00c3", "set": "cut", "lang": "en", "s": 3}, {"id": "music0", "set": "quiet", "lang": "", "s": 10}]
    jobs = make_jobs(every)
    kinds = [j[0] for j in jobs]
    assert [kinds.count(k) for k in ("delay", "given", "auto", "quiet", "delay2")] == [3, N + 1, N + 1, 3, 3], jobs
    assert all((lang is None) == (k == "auto") for k, _, lang in jobs if k != "quiet")
    with tempfile.TemporaryDirectory() as d:  # both models hear the same samples, and the rows keep the job order
        np.arange(100, dtype=np.int16).tofile(os.path.join(d, "prep.raw"))
        for name, obj in (("prep.json", {"x": [10, 5], "y": [50, 2]}), ("jobs.json", [["given", "x", "en"], ["auto", "y", None]])):
            with open(os.path.join(d, name), "w") as f:
                json.dump(obj, f)
        run_jobs(d, "m", lambda x, lang: (str(np.round(x * 32768).astype(int).tolist()), lang, False), lambda s: None)
        with open(os.path.join(d, "m.rows.json"), encoding="utf-8") as f:
            got = json.load(f)
        assert [(r["text"], r["heard"]) for r in got["rows"]] == [("[10, 11, 12, 13, 14]", "en"), ("[50, 51]", None)], got
        assert got["ram"][0] > 10
    print("asr_eval self-check passed")


if __name__ == "__main__":
    {"clips": clips, "run": run, "score": score, "check": check}[sys.argv[1]](*sys.argv[2:])
