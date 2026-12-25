# TEMPORARY benchmark harness (copied into Plugins/ only for a benchmark run; active while ../bench.flag exists).
# - Remote-audio results (the silent benchmark feed) also go to the plugins, like the main route does.
# - The remote-audio route uses the profile's phrase_time_limit like live captions (the engine forces 30 s there).
# - The subtitle overlay runs headless and logs every frame / trace event to probe/display.jsonl.
import json
import os
import re
import sys
import threading
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
LOG = os.path.join(ROOT, "probe", "display.jsonl")
_log_lock = threading.Lock()
TEXT_PAUSE = {"low": 0.0, "now": None, "used": 0}  # a run named TPAUSEnn: pause nn/100 s after a draft ends a sentence


def log(**kw):
    kw["t"] = round(time.time() * 1000)
    with _log_lock, open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(kw, ensure_ascii=False) + "\n")


def install():
    import Plugins

    cls = next(c for c in Plugins.Base.__subclasses__() if c.__name__ == "SubtitleDisplayPlugin")

    def headless(self):
        last = None
        while True:
            finals, live = self.update_queue.get()
            text = "\n".join(finals + [live] if live else finals)
            if text != last:
                log(ev="frame", text=text)
                last = text

    cls.tkinter_thread_func = headless
    cls._trace = lambda self, ev, **kw: log(ev=ev, **kw)
    run = os.path.basename(next((a for a in sys.argv if a.endswith(".yaml")), ""))
    # a run named GATEnn: no new draft once nn hundredths of a second have passed since the last speech chunk
    gate = re.search(r"GATE(\d\d)", run)
    threading.Thread(target=patch_cut_hook, args=(float(f"0.{gate[1]}") if gate else 0.0,), daemon=True).start()
    # a run named EARLYnn: the plugin's early final pass starts after nn/100 s of silence (EARLY00: off). Both can be
    # on: EARLY07GATE10A.
    early = re.search(r"EARLY(\d\d)", run)
    if early:
        cls.init.__globals__["EARLY_FINAL_AFTER"] = float(f"0.{early[1]}")  # the engine doesn't list plugins in sys.modules
    rctx = re.search(r"RCTX(\d{1,4})", run)  # RCTXnnnn: GPU Whisper's encoder window (RCTX0: the whole 30 s)
    if rctx:
        cls.init.__globals__["RUNNER_AUDIO_CTX"] = int(rctx[1])
    if os.environ.get("BENCH_RUNNER_EXE"):  # GPU Whisper from a test build of hushwhisper.exe
        cls.init.__globals__["RUNNER_EXE"] = os.environ["BENCH_RUNNER_EXE"]
    print(f"bench: runner {cls.init.__globals__['RUNNER_EXE']}, window {cls.init.__globals__['RUNNER_AUDIO_CTX']}")
    tp = re.search(r"TPAUSE(\d\d)", run)
    TEXT_PAUSE["low"] = float(f"0.{tp[1]}") if tp else 0.0
    if "HIDE" in run:  # the app's Live line off: drafts are translated but not shown
        cls.cc_live = False
    if "NODRTR" in run:  # drafts are not translated (no English live line): does translating them delay finals?
        orig_sub = cls._submit_translation
        cls._submit_translation = lambda self, text, is_final, *a, **k: orig_sub(self, text, is_final, *a, **k) if is_final else None
    short = re.match(r"SHORT(\d\d)?", run)  # SHORTx: Whisper's encoder sees the clip's length + 1 s, not a padded 30 s
    if short:  # window; SHORTnn: + nn s (for a model trained for short windows, ACFT)
        threading.Thread(target=patch_short_window, args=(int(short[1] or 1) * 100,), daemon=True).start()
    dshort = re.search(r"DSHORT(\d\d)", run)  # DSHORTnn: drafts only, window = clip + nn s; finished lines keep 30 s
    if dshort:
        threading.Thread(target=patch_short_window, args=(int(dshort[1]) * 100, True), daemon=True).start()
    if "DSMALL" in run:  # drafts (live line) run on Whisper small; finished lines keep the profile's model
        threading.Thread(target=patch_draft_model, args=("small-ct2-fp16",), daemon=True).start()
    threading.Thread(target=patch_pass_timing, daemon=True).start()
    # Plugins load while audioprocessor is still importing; patch it once it is complete.
    threading.Thread(target=patch_send_message, daemon=True).start()
    threading.Thread(target=patch_remote_phrase_limit, daemon=True).start()


def is_draft():
    """True inside the engine's draft (live line) pass: its whisper_ai_thread has final_audio False."""
    f = sys._getframe(2)
    while f and f.f_code.co_name != "whisper_ai_thread":
        f = f.f_back
    return f is not None and f.f_locals.get("final_audio") is False


def patch_short_window(extra=100, drafts_only=False):
    """Experiment: pad each window to the clip's length plus `extra` frames (100 = 1 s), not to 30 s; with
    drafts_only, only the live line's passes. If CTranslate2 refuses the shorter input, log it once and go back to
    30 s, so the run still scores."""
    while not hasattr(sys.modules.get("faster_whisper.transcribe"), "WhisperModel"):
        time.sleep(0.2)
    fwt = sys.modules["faster_whisper.transcribe"]
    orig_pad, orig_enc, on, seen = fwt.pad_or_trim, fwt.WhisperModel.encode, [True], [0]

    def pad(array, length=3000, **k):
        n = array.shape[k.get("axis", -1)]
        short = on[0] and (not drafts_only or is_draft())
        return orig_pad(array, min(length, n + extra + n % 2) if short else length, **k)

    def encode(self, features):
        if seen[0] < 5:  # proves the window really shrank (an older faster-whisper pads 30 s before this point)
            seen[0] += 1
            log(ev="short_shape", shape=list(getattr(features, "shape", ())))
        try:
            return orig_enc(self, features)
        except Exception as e:  # noqa: BLE001
            if on[0]:
                on[0] = False
                log(ev="short_error", err=repr(e))
            return orig_enc(self, orig_pad(features, 3000))

    fwt.pad_or_trim, fwt.WhisperModel.encode = pad, encode
    log(ev="short_window_ready")


def patch_pass_timing():
    """Log each Whisper encoder and decoder call: its thread, start and length, so a run shows how long a pass
    takes on the GPU and how often a final pass shares it with a draft (`python bench/passes.py`)."""
    while not hasattr(sys.modules.get("faster_whisper.transcribe"), "WhisperModel"):
        time.sleep(0.2)
    wm = sys.modules["faster_whisper.transcribe"].WhisperModel

    def timed(name, orig):
        def call(self, *a, **k):
            t0 = time.time()
            try:
                return orig(self, *a, **k)
            finally:
                log(ev=name, th=threading.current_thread().name, t0=round(t0 * 1000), ms=round((time.time() - t0) * 1000))
        return call

    wm.encode = timed("enc", wm.encode)
    wm.generate_with_fallback = timed("dec", wm.generate_with_fallback)
    log(ev="pass_timing_ready")


def patch_draft_model(name):
    """Experiment: the engine's draft passes (whisper_ai_thread with final_audio False) go to a second, smaller
    Whisper, so the finished line's pass less often shares the GPU with a draft."""
    while not hasattr(sys.modules.get("faster_whisper.transcribe"), "WhisperModel"):
        time.sleep(0.2)
    wm = sys.modules["faster_whisper.transcribe"].WhisperModel
    small = wm(os.path.join(ROOT, ".cache", "whisper", name), device="cuda", compute_type="int8_float16")
    orig = wm.transcribe

    def transcribe(self, *a, **k):
        f = sys._getframe(1)
        while f and f.f_code.co_name != "whisper_ai_thread":
            f = f.f_back
        if self is not small and f is not None and f.f_locals.get("final_audio") is False:
            return orig(small, *a, **k)
        return orig(self, *a, **k)

    wm.transcribe = transcribe
    log(ev="draft_model_ready", model=name)


def patch_cut_hook(gate=0.0):
    """Log when the recorder queues a final clip for Whisper, and its last speech-chunk time (start_time).
    gate > 0: drop drafts queued after `gate` s of silence, so the final pass doesn't wait behind one."""
    while not hasattr(sys.modules.get("audio_processing_recording"), "AudioProcessor"):
        time.sleep(0.2)
    rec_cls = sys.modules["audio_processing_recording"].AudioProcessor
    orig = rec_cls._queue_audio

    def queue_audio(self, audio_data, final, *a, **k):
        if final:
            log(ev="cut", last=round(self.start_time * 1000))
        elif gate and time.time() - self.start_time > gate:
            log(ev="draft_gated")
            return None
        return orig(self, audio_data, final, *a, **k)

    rec_cls._queue_audio = queue_audio
    log(ev="cut_hook_ready")


def patch_send_message():
    import Plugins
    while not hasattr(sys.modules.get("audioprocessor"), "send_message"):
        time.sleep(0.2)
    audioprocessor = sys.modules["audioprocessor"]
    orig_send = audioprocessor.send_message

    def send_message(predicted_text, result_obj, final_audio, settings, plugins):
        if getattr(settings, "remote_result", None) is not None:
            obj = dict(result_obj, audio_source_id="main")
            log(ev="final_in" if final_audio else "draft_in", text=obj.get("text"),
                tr=obj.get("txt_translation"))
            if TEXT_PAUSE["low"]:  # the engine re-reads pause every 32 ms tick
                ends = (obj.get("text") or "").strip().endswith(("。", "？", "！", "?", "!", "."))
                TEXT_PAUSE["now"] = TEXT_PAUSE["low"] if ends and not final_audio else None
            if final_audio or settings.GetOption("realtime"):
                threading.Thread(target=audioprocessor.plugin_process,
                                 args=(plugins or Plugins.plugins, predicted_text, obj, final_audio, settings)).start()
        return orig_send(predicted_text, result_obj, final_audio, settings, plugins)

    audioprocessor.send_message = send_message
    log(ev="harness_ready")


def patch_remote_phrase_limit():
    while not hasattr(sys.modules.get("remote_audio"), "RemoteSettings"):
        time.sleep(0.2)
    import settings
    cls = sys.modules["remote_audio"].RemoteSettings
    orig = cls.GetOption

    def get_option(self, name):
        if name == "pause" and TEXT_PAUSE["now"] is not None:
            TEXT_PAUSE["used"] += 1
            if TEXT_PAUSE["used"] % 50 == 1:  # proves the recorder reads it (a tick at a time, so sampled)
                log(ev="tpause_used", n=TEXT_PAUSE["used"])
            return TEXT_PAUSE["now"]
        return settings.GetOption(name) if name == "phrase_time_limit" else orig(self, name)

    cls.GetOption = cls.get_option = get_option
    log(ev="phrase_limit_patched", value=settings.GetOption("phrase_time_limit"))


if os.path.exists(os.path.join(ROOT, "bench.flag")):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    install()
