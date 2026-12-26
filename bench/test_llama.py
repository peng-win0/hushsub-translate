# Offline check of the AMD/Intel GPU translator (LlamaRunner, PluginTranslator with fast_model lfm2_vulkan) against a
# fake hushllama.exe: the prompt and settings it gets, Japanese<->English only, NLLB for other pairs and for a refused or
# empty line, and NLLB from then on after a crash, a hang, a bad reply, a failed GPU pass, a GPU too slow, no GPU, no
# READY or no program file. NLLB answers while the runner is still starting.
# This file is also the fake runner: run with FAKE_LLAMA set, it speaks the runner's protocol.
# usage: python bench/test_llama.py
import os
import sys


def fake(mode):
    import time
    if mode == "nogpu":  # hushllama.exe without a Vulkan GPU
        sys.exit(3)
    sys.stderr.write("SECRET-RUNNER-LOG\n")  # the libraries' log; must not reach the engine's console
    sys.stderr.flush()
    if mode == "silent":  # loads forever
        time.sleep(30)
        return
    out = sys.stdout.buffer
    if mode == "chatty":  # a library's log on stdout before READY
        out.write(b"ggml_vulkan: Found 1 Vulkan devices\n")
    out.write(b"READY\r\n")  # a C runtime in text mode ends lines so
    out.flush()
    for n, line in enumerate(sys.stdin.buffer, 1):
        head, _, hx = line.strip().rpartition(b" ")  # "<max new tokens> <penalty>", the prompt as hex
        prompt = bytes.fromhex(hx.decode()).decode()
        if mode == "crash":
            sys.exit(1)
        if mode == "hang":
            time.sleep(30)
        if mode == "bad":
            reply = b"OK 1.0 41 42"  # one field too many
        elif mode == "notok":
            reply = b"READY 1.0 41"
        elif mode == "err":  # every GPU pass fails (a broken driver: the warm-up failed too, READY came anyway)
            reply = b"ERR decode"
        elif mode == "timed":  # the line took the ms it says, written as the real runner writes it (%.1f)
            reply = b"OK %.1f 41" % float(prompt.split("MS")[1].split()[0])
        elif "LONG" in prompt:  # as the real runner refuses a prompt over its context
            reply = b"ERR too long"
        elif "EMPTY" in prompt:
            reply = b"OK 1.0 -"
        elif "CUT" in prompt:  # the token limit can end the output inside a character
            reply = b"OK 1.0 " + (b"cut off at " + "あ".encode()[:2]).hex().encode()
        else:  # a lowercase answer with a subtitle dash and spaces around it, as LFM2 sometimes gives
            # the prompt in brackets: the stripped answer keeps its last newline
            reply = b"OK 1.0 " + f"  - i asked #{n} with {head.decode()} for: [{prompt}]  ".encode().hex().encode()
        out.write(reply + b"\n")
        out.flush()


if os.environ.get("FAKE_LLAMA"):
    fake(os.environ["FAKE_LLAMA"])
    sys.exit(0)

import contextlib, importlib.util, io, queue, subprocess, tempfile, time, types  # noqa: E401, E402

sys.modules["Plugins"] = types.SimpleNamespace(Base=object)
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Plugins", "subtitle_display_plugin.py")
spec = importlib.util.spec_from_file_location("sdp", path)
sdp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sdp)
EXE = sdp.LLAMA_EXE = sys.executable
sdp.LLAMA_MODEL = os.path.abspath(__file__)
sdp.RUNNER_START, sdp.LLAMA_WAIT = 20, 3
tmp = tempfile.mkdtemp()
sdp.STATS_FILE = os.path.join(tmp, "stats")
LANGS = {"src_lang": "jpn_Jpan", "trg_lang": "eng_Latn"}
sys.modules["settings"] = types.SimpleNamespace(GetOption=LANGS.get)

procs = []  # every runner the plugin starts
real_popen = subprocess.Popen


class Popen(real_popen):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        procs.append(self)


subprocess.Popen = Popen


class Tok:  # NLLB's tokenizer as _fast_translate uses it, one token per text
    src_lang = None

    def encode(self, text):
        return [text]

    def convert_ids_to_tokens(self, ids):
        return ids

    def convert_tokens_to_ids(self, tokens):
        return tokens

    def decode(self, ids, skip_special_tokens=False):
        return "".join(ids)


class Tr:  # NLLB in CTranslate2: the target language token, then the translation
    def translate_batch(self, batch, target_prefix, **kw):
        return [types.SimpleNamespace(hypotheses=[[trg, f"nllb:{line[0]}"]]) for line, (trg,) in zip(batch, target_prefix)]


sdp.PluginTranslator._load_fast = lambda self: (Tok(), Tr())


def prompt(task, text):  # LFM2's chat template as the app's tokenizer writes it, in the fake's brackets
    return (f"[<|startoftext|><|im_start|>system\n{task}<|im_end|>\n<|im_start|>user\n{text}<|im_end|>\n"
            "<|im_start|>assistant\n]")


def make(mode, model="lfm2_vulkan", wait_gpu=True):
    """A translator as the plugin makes it with the CPU profile's settings, once NLLB loaded and (wait_gpu) once the
    GPU translator started or failed."""
    os.environ["FAKE_LLAMA"] = mode
    shown = queue.Queue()
    t = sdp.PluginTranslator(lambda seq, text: shown.put(("live", seq, text)),
                             lambda seq, text: shown.put(("final", seq, text)), None, "cpu", False, model)
    t.glossary_file = os.path.join(tmp, "no-glossary.txt")
    end = time.time() + 30
    while t.fast is None and time.time() < end:
        time.sleep(0.05)
    assert t.fast is not None, f"{mode}: translator never loaded"
    while not t.ready and time.time() < end:
        time.sleep(0.05)
    assert t.ready, "the translator never says it is ready: lines that need no translation would not wait their turn"
    if wait_gpu and t.gpu_start is not None:
        t.gpu_start.join(30)
    return t, shown


def line(t, shown, seq, text, src, final=True):
    t.submit(seq, text, final, src)
    try:
        return shown.get(timeout=10)
    except queue.Empty:
        return "nothing shown"


def ended(p, s=5):
    try:
        p.wait(timeout=s)
        return True
    except subprocess.TimeoutExpired:
        return False


def stderr_of(fn):  # what fn's child processes write to this process's stderr
    f = tempfile.TemporaryFile()
    saved = os.dup(2)
    sys.stderr.flush()
    os.dup2(f.fileno(), 2)
    try:
        fn()
    finally:
        os.dup2(saved, 2)
        os.close(saved)
    f.seek(0)
    return f.read()


try:
    # control: a child that inherits stderr writes to the file, so the check below can see a leak
    def control():
        p = real_popen([sys.executable, os.path.abspath(__file__)], env={**os.environ, "FAKE_LLAMA": "ok"},
                       stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        p.stdin.close()
        assert ended(p, 20), "control runner still running"
    assert b"SECRET-RUNNER-LOG" in stderr_of(control), "control: a child's stderr isn't captured"

    # Japanese->English and English->Japanese go to the runner: the app's prompt, 96 new tokens, penalty 1.05
    box = []
    leak = stderr_of(lambda: box.append(make("ok")))
    t, shown = box[0]
    assert b"SECRET-RUNNER-LOG" not in leak, "the runner's log reaches the engine's console"
    assert isinstance(t.gpu, sdp.LlamaRunner) and t.gpu.p is not None, "no GPU translator"
    got = line(t, shown, 1, "こんにちは、元気？", "jpn_Jpan")
    # tidied as LFM2's English: no dash, "I", a capital first letter, no spaces around
    assert got == ("final", 1, "I asked #1 with 96 1.05 for: " + prompt("Translate to English.", "こんにちは、元気？")), \
        f"ja->en: {got}"
    LANGS["trg_lang"] = "jpn_Jpan"
    got = line(t, shown, 2, "Good morning.", "eng_Latn")
    assert got == ("final", 2, "- i asked #2 with 96 1.05 for: " + prompt("Translate to Japanese.", "Good morning.")), \
        f"en->ja (only stripped): {got}"
    LANGS["trg_lang"] = "eng_Latn"
    # another pair: NLLB, the runner not asked (the next line it gets is its 3rd)
    got = line(t, shown, 3, "안녕하세요", "kor_Hang")
    assert got == ("final", 3, "nllb:안녕하세요"), f"ko->en: {got}"
    # a line the runner refuses, and one it leaves empty: NLLB for that line, and the runner is kept
    got = line(t, shown, 4, "LONG", "jpn_Jpan")
    assert got == ("final", 4, "nllb:LONG"), f"refused line: {got}"
    assert t.gpu.p is not None, "a refused line stopped the runner"
    got = line(t, shown, 5, "EMPTY", "jpn_Jpan")
    assert got == ("final", 5, "nllb:EMPTY"), f"empty answer: {got}"
    assert t.gpu.p is not None, "an empty answer stopped the runner"
    # an answer cut inside a character: the whole characters, and the runner is kept
    got = line(t, shown, 6, "CUT", "jpn_Jpan")
    assert got == ("final", 6, "Cut off at"), f"a character cut off at the end: {got}"
    got = line(t, shown, 7, "また明日", "jpn_Jpan", final=False)  # a live-line draft
    assert got == ("live", 7, "I asked #6 with 96 1.05 for: " + prompt("Translate to English.", "また明日")), \
        f"after a refused, an empty and a cut line: {got}"
    assert t.gpu.p is not None and procs[-1].poll() is None, "runner stopped"
    procs[-1].kill()

    # another translator setting: no runner
    n = len(procs)
    t, shown = make("ok", "nllb")
    assert t.gpu is None and len(procs) == n, "a runner started for fast_model nllb"
    assert line(t, shown, 1, "こんにちは", "jpn_Jpan") == ("final", 1, "nllb:こんにちは"), "nllb setting: not NLLB"

    # dies on a line, hangs, answers wrong, fails its GPU pass: that line and every later one from NLLB; the runner is
    # stopped
    for mode in ("crash", "hang", "bad", "notok", "err"):
        t, shown = make(mode)
        r = t.gpu
        assert r is not None, f"{mode}: no GPU translator"
        got = line(t, shown, 1, "こんにちは", "jpn_Jpan")
        assert got == ("final", 1, "nllb:こんにちは"), f"{mode}: {got}"
        assert r.p is None, f"{mode}: a failed runner is still asked"
        assert ended(procs[-1]), f"{mode}: a failed runner is still running"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            got = line(t, shown, 2, "またね", "jpn_Jpan")
        assert got == ("final", 2, "nllb:またね"), f"{mode}, the next line: {got}"
        assert "GPU translator" not in out.getvalue(), f"{mode}: a stopped runner fails again on the next line"

    # a GPU too slow for live captions: once 6 of the last 8 lines each took over 1.5 s, the runner's answer to that
    # line is still shown, the runner stops, and NLLB takes the next
    t, shown = make("timed")
    r = t.gpu
    # a 9 s line that leaves the last 8 as the 9th line comes; 5 slow of 8; a line of exactly 1.5 s: still 5 of 8
    for i, ms in enumerate([9000] + [1500] * 3 + [1501] * 5 + [1500], 1):
        got = line(t, shown, i, f"MS{ms} {i}", "jpn_Jpan")
        assert got == ("final", i, "A") and r.p is not None, f"line {i} ({ms} ms): GPU translator stopped: {got}"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        got = line(t, shown, 11, "MS1501 11", "jpn_Jpan")  # the last 8: 6 over 1.5 s
    assert got == ("final", 11, "A") and r.p is None, f"line 11 (1501 ms): GPU translator kept, or its answer lost: {got}"
    notice = "GPU translator too slow, NLLB on the CPU from here (6 of the last 8 lines over 1500 ms)"
    assert out.getvalue().count(notice) == 1, f"too slow: not one notice: {out.getvalue()}"
    assert ended(procs[-1]), "a GPU translator too slow for live captions is still running"
    got = line(t, shown, 12, "MS1 12", "jpn_Jpan")
    assert got == ("final", 12, "nllb:MS1 12"), f"after a GPU translator too slow: {got}"

    # never starts: no Vulkan GPU (exit 3), never READY, something else first, no program file: NLLB, and a notice
    sdp.RUNNER_START = 2
    for mode in ("nogpu", "silent", "chatty", "missing"):
        sdp.LLAMA_EXE = os.path.join(tmp, "no-hushllama.exe") if mode == "missing" else EXE
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            t, shown = make(mode)
        assert t.gpu is None, f"{mode}: taken as a GPU translator"
        assert "GPU translator did not start; NLLB on the CPU" in out.getvalue(), f"{mode}: no notice"
        assert line(t, shown, 1, "こんにちは", "jpn_Jpan") == ("final", 1, "nllb:こんにちは"), f"{mode}: not NLLB"
        if mode == "silent":
            assert ended(procs[-1]), "a runner that never got ready is still running"
    sdp.LLAMA_EXE = EXE

    # while the runner is still starting, NLLB answers (the start has its own thread)
    sdp.RUNNER_START = 4
    t0 = time.time()
    t, shown = make("silent", wait_gpu=False)
    got = line(t, shown, 1, "こんにちは", "jpn_Jpan")
    took = time.time() - t0
    assert got == ("final", 1, "nllb:こんにちは") and took < 2, f"NLLB waited for the runner's start: {took:.1f} s, {got}"
    t.gpu_start.join(15)
    assert t.gpu is None and ended(procs[-1]), "silent: taken, or still running after its start time"
    sdp.RUNNER_START = 20
finally:
    for p in procs:
        p.kill()
print("test_llama: all checks passed")
