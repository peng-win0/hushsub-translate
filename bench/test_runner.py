# Offline check of the AMD/Intel GPU Whisper swap (WhisperRunner, vulkan_whisper) against a fake hushwhisper.exe:
# start, answers, crash, hang, bad replies, two lines at once, a short line, a GPU too slow, and that the runner's
# log goes nowhere.
# This file is also the fake runner: run with FAKE_RUNNER set, it speaks the runner's protocol.
# usage: python bench/test_runner.py
import os
import sys


def fake(mode):
    import queue
    import struct
    import threading
    import time
    if mode == "nogpu":  # hushwhisper.exe without a Vulkan GPU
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
    reqs = queue.Queue()

    def read():
        inp = sys.stdin.buffer
        while head := inp.readline():
            reqs.put((head.strip(), inp.read(4 * int(head.split()[0]))))
        reqs.put(None)
    threading.Thread(target=read, daemon=True).start()
    while (r := reqs.get()) is not None:
        head, audio = r
        if mode == "crash":
            sys.exit(1)
        if mode == "hang":
            time.sleep(30)
        time.sleep(0.3)  # one line's work: another request arriving meanwhile means two were sent at once
        first = struct.unpack_from("<f", audio)[0]
        if mode == "bad":
            reply = b"OK 1 ja 2 0 100 0.0100 41"  # says 2 segments, has 1
        elif mode == "err":
            reply = b"ERR 1 ja 0"
        elif len(audio) < 4 * 1600:  # under 100 ms: no pass, no text, as the real runner answers
            reply = b"OK 0 " + (b"-" if head.split()[1] == b"auto" else head.split()[1]) + b" 0"
        else:
            text = b"%s|%d|%g|%s" % (head, len(audio) // 4, first, b"" if reqs.empty() else b"overlap")
            lang = b"-" if first < 0 and head.split()[1] == b"auto" else b"ja"  # no language found
            ms = first * 1000 if mode == "timed" else 1.0  # "timed": the line took (first sample x 1000) ms
            # the time as the real runner writes it (%.1f)
            reply = b"OK %.1f " % ms + lang + b" 2 0 150 0.0100 " + text.hex().encode() + b" 150 200 0.5000 -"
        out.write(reply + b"\n")
        out.flush()


if os.environ.get("FAKE_RUNNER"):
    fake(os.environ["FAKE_RUNNER"])
    sys.exit(0)

import importlib.util, subprocess, tempfile, threading, time, types  # noqa: E401, E402

import numpy as np  # noqa: E402

sys.modules["Plugins"] = types.SimpleNamespace(Base=object)
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Plugins", "subtitle_display_plugin.py")
spec = importlib.util.spec_from_file_location("sdp", path)
sdp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sdp)
sdp.RUNNER_EXE, sdp.RUNNER_MODEL = sys.executable, os.path.abspath(__file__)
sdp.RUNNER_START, sdp.RUNNER_WAIT = 20, 3

procs = []  # every runner the plugin starts
real_popen = subprocess.Popen


class Popen(real_popen):
    deny_kill = False  # as Windows answers for a process it won't let us end

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        procs.append(self)

    def kill(self):
        if Popen.deny_kill:
            raise PermissionError(13, "Access is denied")
        super().kill()


subprocess.Popen = Popen
CPU = [("cpu", 0, 1, 0)]  # what the engine's own Whisper says
ARGS = ("small", "cpu", "int8", 8, 1, 0)  # the engine's call in CPU mode


class CT2:  # the engine's own Whisper on the CPU (faster-whisper's WhisperModel)
    def transcribe(self, audio, **kw):
        return ([types.SimpleNamespace(text="cpu", start=0, end=1, no_speech_prob=0)],
                types.SimpleNamespace(language="ja", language_probability=1))


def engine():
    """A fresh stand-in for the engine's FasterWhisper (v1.3.20.1): __init__ loads, transcribe raises the log-prob
    threshold by 0.3 for a "-v3" model and calls model.transcribe with faster-whisper's names. (The engine then reads
    each segment's text, start, end and no_speech_prob, and info.language and info.language_probability.)"""
    class FW:
        model, loaded_model_size, loads, loaded = None, "", 0, None

        def __init__(self, model, device="cpu", compute_type="float32", cpu_threads=0, num_workers=1, device_index=0):
            if self.model is None:
                self.load_model(model, device, compute_type, cpu_threads, num_workers, device_index)

        def load_model(self, model, device="cpu", compute_type="float32", cpu_threads=0, num_workers=1, device_index=0):
            FW.loads += 1
            FW.loaded = (model, device, compute_type, cpu_threads, num_workers, device_index)
            self.loaded_model_size = model
            self.model = CT2()

        def transcribe(self, audio, language="ja", temperature=(0.0, 0.2, 0.4, 0.6, 0.8, 1.0), logprob_threshold=-1.0,
                       no_speech_threshold=0.8, beam_size=1):
            if "-v3" in self.loaded_model_size:
                logprob_threshold += .3
            return self.model.transcribe(audio, task="transcribe", language=language,
                                         log_prob_threshold=logprob_threshold, no_speech_threshold=no_speech_threshold,
                                         temperature=temperature, beam_size=beam_size)
    sys.modules["Models.STT.faster_whisper"] = types.SimpleNamespace(FasterWhisper=FW)
    return FW


def start(mode):
    os.environ["FAKE_RUNNER"] = mode
    FW = engine()
    sdp.vulkan_whisper()
    return FW, FW(*ARGS)


def tr(model, audio, **kw):  # [(text, start, end, no-speech prob)], (language, its probability); or what was raised
    try:
        segs, info = model.transcribe(audio, **kw)
        return [(s.text, s.start, s.end, s.no_speech_prob) for s in segs], (info.language, info.language_probability)
    except Exception as e:  # noqa: BLE001
        return f"raised {type(e).__name__}", None


def ended(p, s=5):
    try:
        p.wait(timeout=s)
        return True
    except subprocess.TimeoutExpired:
        return False


def in_thread(fn, s=10):
    out = []
    t = threading.Thread(target=lambda: out.append(fn()), daemon=True)
    t.start()
    t.join(s)
    return out[0] if out else "still waiting"


def stderr_of(fn):  # what fn's child processes write to this process's stderr
    tmp = tempfile.TemporaryFile()
    saved = os.dup(2)
    sys.stderr.flush()
    os.dup2(tmp.fileno(), 2)
    try:
        fn()
    finally:
        os.dup2(saved, 2)
        os.close(saved)
    tmp.seek(0)
    return tmp.read()


speech = np.full(16000, 0.25)  # 1 s; float64, as the engine may pass
try:
    # control: a child that inherits stderr writes to the file, so the check below can see a leak
    def control():
        p = real_popen([sys.executable, os.path.abspath(__file__)], env={**os.environ, "FAKE_RUNNER": "ok"},
                       stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        p.stdin.close()
        assert ended(p, 20), "control runner still running"
    assert b"SECRET-RUNNER-LOG" in stderr_of(control), "control: a child's stderr isn't captured"

    # answers: the request carries the engine's settings, a token limit for the line's length (40, and 20 a second) and
    # the audio as float32
    box = []
    leak = stderr_of(lambda: box.append(start("ok")))
    FW, fw = box[0]
    assert b"SECRET-RUNNER-LOG" not in leak, "the runner's log reaches the engine's console"
    assert FW.loads == 0 and isinstance(fw.model, sdp.WhisperRunner), "the engine's Whisper loaded beside the runner"
    segs, lang = tr(fw, speech)
    # -0.7 = -1.0 + 0.3: the engine read "-v3"; nothing after the last "|": one request at a time
    assert segs == [("16000 ja 0.2 -0.7 0.8 1 60 1024|16000|0.25|", 0, 1.5, 0.01), ("", 1.5, 2, 0.5)], f"answer: {segs}"
    assert lang == ("ja", 1.0), f"language given: {lang}"  # as faster-whisper gives for a language it was told
    segs, lang = tr(fw, speech, language=None, temperature=0, beam_size=5)
    assert segs[0][0] == "16000 auto 0 -0.7 0.8 5 60 1024|16000|0.25|", f"auto, no fallback, beam 5: {segs}"
    assert lang == ("ja", None), f"language found: {lang}"
    segs, lang = tr(fw, -speech, language=None)
    assert segs[0][0].startswith("16000 auto "), f"no language found: {segs}"
    assert lang == (None, None), f"no language found: {lang}"
    # the engine's final pass and the early one at the same time: one request at a time, each gets its own answer
    got = []
    a = threading.Thread(target=lambda: got.append(tr(fw, np.full(24000, 0.5))[0][0][0]))
    a.start()
    b = tr(fw, np.full(8000, -0.5))[0][0][0]
    a.join(10)
    assert b == "8000 ja 0.2 -0.7 0.8 1 50 1024|8000|-0.5|" and got == ["24000 ja 0.2 -0.7 0.8 1 70 1024|24000|0.5|"], \
        f"two at once: {(b, got)}"
    # a short line, smaller than Python's 8 KB write buffer on the pipe, goes out at once
    assert tr(fw, np.full(1600, 0.25))[0][0][0] == "1600 ja 0.2 -0.7 0.8 1 42 1024|1600|0.25|", "a short line waits in the buffer"
    # under 100 ms the runner answers at once with no segments
    assert tr(fw, np.full(1599, 0.25)) == ([], ("ja", 1.0)), f"under 100 ms: {tr(fw, np.full(1599, 0.25))}"
    # the 20.48 s window holds lines up to 18.98 s (1.5 s to spare); a longer one gets the whole 30 s
    assert tr(fw, np.full(303680, 0.25))[0][0][0].endswith(" 1024|303680|0.25|"), "an 18.98 s line: not the short window"
    assert tr(fw, np.full(303681, 0.25))[0][0][0].endswith(" 1 419 0|303681|0.25|"), "a longer line: not the whole window"
    assert FW.loads == 0 and procs[-1].poll() is None, "runner stopped"
    procs[-1].kill()

    # a GPU too slow for live captions: once 6 of the last 8 lines each took over 1.5 s (a line with the whole window
    # counted at 1024/1500 of its time), the runner answers that line and stops, and the engine's Whisper takes the next
    FW, fw = start("timed")
    r = fw.model
    # a 9 s line (temperature fallback) that leaves the last 8 as the 9th line comes; 5 slow of 8; a line of exactly
    # 1.5 s; a 2 s line with the whole window (20 s of audio: 1365 ms): still 5 of 8, it stays
    steps = [(9000, 16000)] + [(1000, 16000)] * 3 + [(2000, 16000)] * 5 + [(1500, 16000), (2000, 320000)]
    for i, (ms, n) in enumerate(steps):
        segs = tr(fw, np.full(n, ms / 1000))[0]
        assert segs != CPU and r.p is not None, f"line {i + 1} ({ms} ms): GPU Whisper stopped"
    segs = tr(fw, np.full(16000, 2.0))[0]  # the last 8: 6 over 1.5 s
    assert segs[0][0].endswith("|16000|2|") and r.p is None, f"line 12 (2000 ms): GPU Whisper kept, or its answer lost: {segs}"
    assert ended(procs[-1]), "a runner too slow for live captions is still running"
    assert tr(fw, speech)[0] == CPU and FW.loads == 1 and FW.loaded == ARGS, \
        f"after a runner too slow: not the CPU's text {(FW.loads, FW.loaded)}"

    # no Vulkan GPU (exit 3): the engine's Whisper on the CPU, at once, with the engine's settings
    t = time.time()
    FW, fw = start("nogpu")
    assert FW.loads == 1 and FW.loaded == ARGS and isinstance(fw.model, CT2), f"no GPU: {(FW.loads, FW.loaded)}"
    assert time.time() - t < 10, f"no GPU: waited {time.time() - t:.0f} s for a runner that had exited"
    assert tr(fw, speech)[0] == CPU, "no GPU: not the CPU's text"

    # never ready: the engine's Whisper on the CPU after RUNNER_START; the runner is stopped
    sdp.RUNNER_START = 1
    t = time.time()
    FW, fw = start("silent")
    sdp.RUNNER_START = 20
    assert FW.loads == 1 and isinstance(fw.model, CT2), "no fallback when the runner never gets ready"
    assert time.time() - t < 10, f"never ready: waited {time.time() - t:.0f} s"
    assert ended(procs[-1]), "a runner that never got ready is still running"

    # something other than READY first: the engine's Whisper on the CPU
    FW, fw = start("chatty")
    assert FW.loads == 1 and isinstance(fw.model, CT2), "a runner that printed something else was taken as ready"

    # dies on a line, and Windows refuses to end it: that line and the next from the engine's Whisper, loaded once
    FW, fw = start("crash")
    r = fw.model
    Popen.deny_kill = True
    assert tr(fw, speech)[0] == CPU, f"crash: {tr(fw, speech)}"
    Popen.deny_kill = False
    assert FW.loads == 1 and FW.loaded == ARGS, f"crash: {(FW.loads, FW.loaded)}"
    assert r.p is None, "a stopped runner is still asked"
    assert tr(r, speech, language="ja", log_prob_threshold=-1, no_speech_threshold=.8)[0] == CPU, \
        "a line that waited: not the CPU's text"
    assert FW.loads == 1, f"the engine's Whisper loaded {FW.loads} times"

    # stops answering: the line goes to the engine's Whisper after RUNNER_WAIT, and the runner is stopped
    FW, fw = start("hang")
    assert in_thread(lambda: tr(fw, speech)[0]) == CPU, "a hung runner holds the line"
    assert ended(procs[-1]), "a hung runner is still running"

    for mode in ("bad", "err"):  # a reply with the wrong number of fields; a reply that isn't OK
        FW, fw = start(mode)
        assert in_thread(lambda: tr(fw, speech)[0]) == CPU, f"{mode} reply taken"
        procs[-1].kill()

    # an engine without faster-whisper: nothing to swap
    del sys.modules["Models.STT.faster_whisper"]
    try:
        sdp.vulkan_whisper()
    except Exception as e:  # noqa: BLE001
        raise AssertionError(f"vulkan_whisper raised {type(e).__name__} without the engine module") from None

    # the plugin swaps only when the profile's setting is on
    class Stub(sdp.SubtitleDisplayPlugin):
        root = object()  # no caption window

        def __init__(self, on):
            self.on = on

        def init_plugin_settings(self, *a, **k):
            pass

        def get_plugin_setting(self, name, default=None):
            return {"transcription_limit": 3, "transcription_display_time": 15, "whisper_vulkan": self.on}.get(name)

        def is_enabled(self, default=True):
            return True

        def stop(self):  # init() calls it when a caption window is already up
            pass

    for on in (False, True):
        FW = engine()
        orig = FW.load_model
        sdp.EARLY_FINAL_STARTED.clear()
        Stub(on).init()
        assert (FW.load_model is not orig) == on, f"whisper_vulkan {on}: load_model swapped: {FW.load_model is not orig}"
finally:
    Popen.deny_kill = False
    for p in procs:
        p.kill()
print("test_runner: all checks passed")
