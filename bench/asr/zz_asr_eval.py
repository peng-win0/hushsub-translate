# TEMPORARY speech recognition eval (copied into Plugins/ only for a run by bench/asr/asr-run.sh; active while
# ../asr_eval.flag exists: its two lines are bench/asr and the results folder). It runs the engine's own Whisper call,
# with the arguments the engine used for one live line, over every job; only the language changes. It also writes the
# audio after the engine's loudness and silence steps (prep.raw), which the other models then hear too.
import json
import os
import sys
import threading
import time
import traceback

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
FLAG = os.path.join(ROOT, "asr_eval.flag")


def say(msg):
    print(f"ASR_EVAL: {msg}", flush=True)


def prepare(np, out):
    import audio_tools
    import settings
    g = settings.GetOption
    if g("denoise_audio") or g("vad_on_full_clip"):
        raise RuntimeError("the profile changes the audio in a way this eval does not copy")
    pcm = np.fromfile(os.path.join(out, "clips.raw"), np.int16)
    with open(os.path.join(out, "clips.json"), encoding="utf-8") as f:
        clips = json.load(f)
    prep, at, kept = {}, 0, 0
    with open(os.path.join(out, "prep.raw"), "wb") as f:
        for c in clips:
            x = pcm[c["at"]:c["at"] + c["n"]]
            y = x
            if g("normalize_enabled") and x.any():
                y = audio_tools.convert_audio_datatype_to_float(y)
                y, _ = audio_tools.normalize_audio_lufs(y, 16000, g("normalize_lower_threshold"), g("normalize_upper_threshold"),
                                                        g("normalize_gain_factor"), verbose=False)
                y = audio_tools.convert_audio_datatype_to_integer(y, np.int16)
            if g("silence_cutting_enabled"):
                y = audio_tools.remove_silence_parts(y, 16000, silence_offset=g("silence_offset"), max_silence_length=g("max_silence_length"),
                                                     keep_silence_length=g("keep_silence_length"), verbose=False)
            y = np.asarray(y, np.int16)
            if len(y) < 1600:  # everything cut as silence: the engine sends nothing on, so give both models the clip as it was
                y, kept = x, kept + 1
            f.write(y.tobytes())
            prep[c["id"]] = [at, len(y)]
            at += len(y)
    with open(os.path.join(out, "prep.json"), "w") as f:
        json.dump(prep, f)
    say(f"prepared {len(prep)} clips, {at / 16000 / 60:.0f} min ({kept} were all silence and stay as they were)")


def main():
    try:
        with open(FLAG, encoding="utf-8") as f:
            here, out = f.read().splitlines()[:2]
        while not hasattr(sys.modules.get("Models.STT.faster_whisper"), "FasterWhisper"):
            time.sleep(0.2)
        import numpy as np
        cls = sys.modules["Models.STT.faster_whisper"].FasterWhisper
        orig, last = cls.transcribe, {}

        def spy(self, audio_sample, *a, **kw):
            res = orig(self, audio_sample, *a, **kw)
            last.update(model=self, a=a, kw=kw, t=time.time(), res=res)
            return res
        cls.transcribe = spy
        while not last or time.time() - last["t"] < 8:  # until the line fed by asr-run.sh has gone through
            time.sleep(0.5)
        cls.transcribe = orig
        model, a, kw, res = last["model"], last["a"], last["kw"], last["res"]
        if a or not isinstance(res, dict) or "text" not in res:
            raise RuntimeError(f"the engine's Whisper call has changed: {len(a)} arguments, {type(res).__name__}")
        say(f"live line: {len(res['text'])} characters, language {res.get('language')}; arguments {kw}")
        prepare(np, out)

        def transcribe(x, lang):
            r = orig(model, x, **dict(kw, language=lang))
            return r["text"], r.get("language"), False
        import importlib.util
        spec = importlib.util.spec_from_file_location("asr_eval_jobs", os.path.join(here, "asr_eval.py"))
        jobs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(jobs)
        jobs.run_jobs(out, "whisper", transcribe, say)
        say("DONE")
    except Exception:
        traceback.print_exc()
        say("DONE (crashed)")


if os.path.exists(FLAG):
    threading.Thread(target=main, daemon=True).start()
