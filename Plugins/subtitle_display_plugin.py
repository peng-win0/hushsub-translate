# ============================================================
# Subtitles Display Plugin for Whispering Tiger
# V1.0.13
# See https://github.com/Sharrnah/whispering-ui
# ============================================================
#
import Plugins
import tkinter as tk
import tkinter.font as tkfont
import contextlib
import gc
import hashlib
import json
import os
import re
import shutil
import struct
import threading
import queue
import time
import traceback
import unicodedata
from collections import Counter, deque

# torch.hub asks github.com for the voice detector's default branch on each load, even with the model cached: a
# privacy leak and, offline, a ~2 s stall that drops audio. Use the cached copy when there is one. (The engine's
# loads come after this file is imported: measured, no connection once the model is downloaded.)
try:
    import torch.hub as _hub
    _parse_repo_info = _hub._parse_repo_info

    def _local_first(github):
        if ":" not in github and github.count("/") == 1:
            owner, name = github.split("/")
            for ref in ("main", "master"):
                if os.path.isdir(os.path.join(_hub.get_dir(), f"{owner}_{name}_{ref}")):
                    return owner, name, ref
        return _parse_repo_info(github)
    _hub._parse_repo_info = _local_first
except Exception:
    pass


def print_error(e):
    """Prints an error's kind and where it happened, never its message: that may quote a caption, and captions.ps1
    copies this console to the log (.captions-log)."""
    print("SubtitleDisplayPlugin:", type(e).__name__, "at",
          ", ".join(f"{f.name}:{f.lineno}" for f in traceback.extract_tb(e.__traceback__)))


def changed_files(folder, hashes):
    """The files in folder that are missing or don't match their SHA-256. Each one that doesn't match is renamed to
    name.bad, so the download fetches it again."""
    bad = []
    for name, sha in hashes.items():
        path = os.path.join(folder, name)
        try:
            with open(path, "rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() == sha:
                    continue
            os.replace(path, path + ".bad")
        except FileNotFoundError:
            pass
        bad.append(name)
    return bad


MAX_SCREEN_LINES = 2  # YouTube-style: never show more than this many wrapped lines
# Whisper's text is untrusted: any audio, even a video someone plays, can make it loop. Only its newest MAX_TEXT
# characters are checked, translated and shown; a spoken line, or a streaming line at its maximum, is never longer.
MAX_TEXT = 2000
# Scrolling back: the wheel over the captions shows earlier lines. The last HISTORY_LINES finished lines (about an
# hour) are kept in memory only, never on disk, and gone when the captions stop. After HISTORY_IDLE seconds without
# scrolling, the live captions come back by themselves.
HISTORY_LINES = 1000
HISTORY_IDLE = 15
HISTORY_HINT = "Earlier captions: scroll down or click for live"

# Fast translator for the live line (NLLB-600M, CTranslate2 format), used when the engine sends untranslated text.
FAST_MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".cache", "nllb200_ct2", "small")
_NLLB_CODE = re.compile(r"^[a-z]{3}_[A-Z][a-z]{3}$")
# Second-pass translator for Japanese<->English only (LFM2-350M-ENJP-MT, ~0.7 GB, downloaded on first use).
# Measured 2026-09-28 on stream-style lines: NLLB drops half of many sentences, LFM2 keeps them (MiLMMT is
# better still). Too slow for the live line under load (~0.8 s), so it only re-translates finals.
LFM2_REPO = "LiquidAI/LFM2-350M-ENJP-MT"
LFM2_REVISION = "80367784d525777ad7565b24534ba5810eeac59f"  # the benchmarked commit: a changed repo can't swap the model
LFM2_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".cache", "lfm2_enjp", "LFM2-350M-ENJP-MT")
# SHA-256 of every file at that commit, taken 2026-12-04 from files that matched the etags Hugging Face sent (SHA-256
# for the weights, git's SHA-1 for the rest). Its downloader checks only a file's length, so the plugin checks each file
# before its first use, like the other models.
LFM2_SHA256 = {
    "chat_template.jinja": "89e790f027916b5a2bca145a6a8454e06ffc7a5043bf3b6d97829aff86bb543f",
    "config.json": "f6c60a3c04605a1d50161f872ed8f618cc6a320c989a76a8bdc45e3293aac913",
    "generation_config.json": "93a20028b6fb1f83d8ab33bcad0dd3878f74975dd4881e5435bc6d5dd21915bc",
    "model.safetensors": "dc2e535657c3fc70508129cf3310147f86bf9bd39122ce5fd0ed2b65b8313f5c",
    "special_tokens_map.json": "742aefe2b7dec496e8caffdba03a75d0c1a9925d53bd3f3e0d388c96b591b6f4",
    "tokenizer.json": "fbb4071ea653afe958c24562139c2c09618f90bb6bf50d7669dfe10a0fa02e68",
    "tokenizer_config.json": "7ca0d77fb4efd7a7b3b957ef1f7749de4143e163e36eddfdf5a3de6822825eb8",
}
_LFM2_PROMPTS = {"eng_Latn": "Translate to English.", "jpn_Jpan": "Translate to Japanese."}
# MiLMMT-46-1B (the engine's best translator) converted to CTranslate2: same translations as the engine's
# transformers version, ~0.26 s instead of ~1.3 s per line (2026-09-28), fast enough for the live line.
# Converted once from the engine's download in .cache/milmmt.
MILMMT_HF_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".cache", "milmmt", "MiLMMT-46-1B-v1.0")
MILMMT_CT2_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".cache", "milmmt_ct2", "MiLMMT-46-1B-v1.0")
MILMMT4B_HF_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".cache", "milmmt", "MiLMMT-46-4B-v1.0")
MILMMT4B_CT2_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".cache", "milmmt_ct2", "MiLMMT-46-4B-v1.0")
_MILMMT_FILES = ["tokenizer.json", "tokenizer_config.json", "special_tokens_map.json", "tokenizer.model",
                 "added_tokens.json", "generation_config.json"]
_LANGUAGE_NAMES = {"jpn_Jpan": "Japanese", "eng_Latn": "English", "kor_Hang": "Korean", "zho_Hans": "Chinese (Simplified)",
                   "zho_Hant": "Chinese (Traditional)", "ind_Latn": "Indonesian", "spa_Latn": "Spanish",
                   "por_Latn": "Portuguese", "fra_Latn": "French", "deu_Latn": "German", "rus_Cyrl": "Russian",
                   "vie_Latn": "Vietnamese", "tur_Latn": "Turkish", "ita_Latn": "Italian", "pol_Latn": "Polish",
                   "nld_Latn": "Dutch", "arb_Arab": "Arabic", "azj_Latn": "Azerbaijani", "bul_Cyrl": "Bulgarian",
                   "ben_Beng": "Bengali", "cat_Latn": "Catalan", "ces_Latn": "Czech", "dan_Latn": "Danish",
                   "ell_Grek": "Greek", "pes_Arab": "Persian", "fin_Latn": "Finnish", "heb_Hebr": "Hebrew",
                   "hin_Deva": "Hindi", "hrv_Latn": "Croatian", "hun_Latn": "Hungarian", "kaz_Cyrl": "Kazakh",
                   "khm_Khmr": "Khmer", "lao_Laoo": "Lao", "zsm_Latn": "Malay", "mya_Mymr": "Burmese",
                   "nob_Latn": "Norwegian", "ron_Latn": "Romanian", "slk_Latn": "Slovak", "slv_Latn": "Slovenian",
                   "swe_Latn": "Swedish", "tam_Taml": "Tamil", "tha_Thai": "Thai", "tgl_Latn": "Tagalog",
                   "urd_Arab": "Urdu", "uzn_Latn": "Uzbek", "yue_Hant": "Cantonese"}  # every MiLMMT-46 language, its names
# Spoken "Auto" (profile current_language: auto): Whisper's detected language -> the translator's code
WHISPER_TO_NLLB = {"ja": "jpn_Jpan", "en": "eng_Latn", "ko": "kor_Hang", "zh": "zho_Hans", "id": "ind_Latn",
                   "es": "spa_Latn", "pt": "por_Latn", "fr": "fra_Latn", "de": "deu_Latn", "ru": "rus_Cyrl",
                   "vi": "vie_Latn", "tr": "tur_Latn", "it": "ita_Latn", "pl": "pol_Latn", "nl": "nld_Latn",
                   "ar": "arb_Arab", "az": "azj_Latn", "bg": "bul_Cyrl", "bn": "ben_Beng", "ca": "cat_Latn",
                   "cs": "ces_Latn", "da": "dan_Latn", "el": "ell_Grek", "fa": "pes_Arab", "fi": "fin_Latn",
                   "he": "heb_Hebr", "hi": "hin_Deva", "hr": "hrv_Latn", "hu": "hun_Latn", "kk": "kaz_Cyrl",
                   "km": "khm_Khmr", "lo": "lao_Laoo", "ms": "zsm_Latn", "my": "mya_Mymr", "no": "nob_Latn", "nn": "nob_Latn",
                   "ro": "ron_Latn", "sk": "slk_Latn", "sl": "slv_Latn", "sv": "swe_Latn", "ta": "tam_Taml",
                   "th": "tha_Thai", "tl": "tgl_Latn", "ur": "urd_Arab", "uz": "uzn_Latn", "yue": "yue_Hant"}
# Caption style picked in the app (CaptionsApp.ps1): size %, color, background %. Re-read when the file changes.
APP_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app-settings.json")
# YouTube's caption options, same names and values as in the app
CAPTION_COLORS = {"White": "#FFFFFF", "Yellow": "#FFFF00", "Green": "#00FF00", "Cyan": "#00FFFF", "Blue": "#0000FF",
                  "Magenta": "#FF00FF", "Red": "#FF0000", "Black": "#080808"}
CAPTION_FONTS = {"Proportional Sans-Serif": ("Roboto", "Arial"), "Monospaced Sans-Serif": ("Lucida Console", "Consolas"),
                 "Proportional Serif": ("Times New Roman",), "Monospaced Serif": ("Courier New",),
                 "Casual": ("Comic Sans MS",), "Cursive": ("Monotype Corsiva", "Segoe Script"), "Small Capitals": ("Arial",)}


def edge_copies(edge, u):
    """(dx, dy, color) copies drawn under the text for YouTube's character edge styles, u = offset in pixels."""
    h = max(1, u // 2)
    dark, light = "#222222", "#CCCCCC"
    return {"Drop Shadow": [(u, u, dark)],
            "Raised": [(-h, -h, light), (h, h, dark)],
            "Depressed": [(h, h, light), (-h, -h, dark)],
            "Outline": [(dx * u, dy * u, dark) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]}.get(edge, [])


def rounded_box(canvas, x1, y1, x2, y2, r, **kw):
    """A box with round corners of radius r (Tk has none): a smooth polygon. Tk curves each corner from the midpoints
    beside it, so the points sit 2r from the corners; never more than half a side."""
    d = max(0, min(2 * r, (x2 - x1) / 2, (y2 - y1) / 2))
    return canvas.create_polygon(x1 + d, y1, x2 - d, y1, x2, y1, x2, y1 + d, x2, y2 - d, x2, y2, x2 - d, y2, x1 + d, y2,
                                 x1, y2, x1, y2 - d, x1, y1 + d, x1, y1, smooth=True, **kw)


# Median translation time of recent lines, read by CaptionsApp.ps1 (Auto steps down a mode if this GPU is too slow).
STATS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".captions-stats")
# there while the translator is prepared (first start only, minutes): the app isn't "On" yet and keeps the engine open
PREPARING_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".captions-preparing")
# Where the user dragged the captions: one place for every mode, and kept by app updates (which replace the profiles).
POSITION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".captions-position")
# The app's Stop: while this file exists the captions hide and the engine doesn't listen (its models stay loaded)
PAUSE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".captions-paused")
# The app's Move buttons, for people who can't drag: "dx dy" in 100%-scale pixels, removed once the captions moved
MOVE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".captions-move")
# Held by the app window while it's open (CaptionsApp.ps1). A paused engine whose app was killed or crashed closes
# itself: nothing else would, and it holds GBs of GPU memory while nothing shows.
APP_MUTEX = "Local\\PrivateCaptionsApp"
APP_CHECK_TICKS = 125  # every ~2 s while paused


def desktop(root):
    """(left, top, width, height) of the whole desktop, every monitor; Tk only knows the main one."""
    try:
        import ctypes
        metric = ctypes.windll.user32.GetSystemMetrics
        left, top, width, height = (metric(i) for i in (76, 77, 78, 79))  # SM_XVIRTUALSCREEN ... SM_CYVIRTUALSCREEN
        if width > 0 and height > 0:
            return left, top, width, height
    except Exception:
        pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def no_focus(window):
    """Clicking, dragging or scrolling the captions must not take the keyboard from the video or game below them
    (YouTube's keys stopped working, a full-screen game could minimize): Windows' WS_EX_NOACTIVATE."""
    try:
        import ctypes
        user32 = ctypes.WinDLL("user32")
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        window.update_idletasks()
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()  # Tk's frame window around the canvas
        user32.SetWindowLongW(hwnd, -20, user32.GetWindowLongW(hwnd, -20) | 0x08000000)  # GWL_EXSTYLE
    except (AttributeError, OSError):
        pass  # not Windows


def app_open():
    """False once the app window's process is gone (closed or crashed): its mutex goes with it."""
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenMutexW.restype = ctypes.c_void_p
        kernel32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    except (AttributeError, OSError):
        return True  # not Windows
    handle = kernel32.OpenMutexW(0x00100000, False, APP_MUTEX)  # SYNCHRONIZE
    if handle:
        kernel32.CloseHandle(handle)
        return True
    return ctypes.get_last_error() != 2  # ERROR_FILE_NOT_FOUND: no app; any other error: assume it's there


def close_console():
    """Closes this engine's console as the app's Stop does (its X): captions.ps1 and the engine exit gracefully."""
    import ctypes
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    kernel32.GetConsoleWindow.restype = ctypes.c_void_p
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    console = kernel32.GetConsoleWindow()
    if console:
        user32.PostMessageW(console, 0x0010, None, None)  # WM_CLOSE


def show_window(window, show):
    """Hides or shows a window without activating it (Tk's deiconify would take the keyboard from the video)."""
    try:
        import ctypes
        user32 = ctypes.WinDLL("user32")
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow(user32.GetParent(window.winfo_id()) or window.winfo_id(), 8 if show else 0)  # SW_SHOWNA, SW_HIDE
    except (AttributeError, OSError):
        (window.deiconify if show else window.withdraw)()  # not Windows


def on_screen(x, y, width, height, screen):
    """(x, y) pulled back so a width x height window stays on the desktop (a monitor was unplugged, dragged too far).
    Exactly where the user dragged it otherwise, also over the taskbar."""
    # The box around all monitors, so a gap between monitors of different sizes counts as on screen
    left, top, w, h = screen
    return max(left, min(x, left + w - width)), max(top, min(y, top + h - height))


def gpu_compute_type(ctranslate2, wanted):
    # CTranslate2 refuses a compute type the GPU can't run instead of falling back: bfloat16 needs an RTX 30+,
    # float16 an RTX 20 / GTX 16+. Older GPUs (GTX 10+) get int8 weights with float32 math.
    return wanted if wanted in ctranslate2.get_supported_compute_types("cuda") else "int8_float32"


def text_only(hf_dir):
    """MiLMMT 4B ships as Gemma3ForConditionalGeneration (text + vision); CTranslate2 converts only the text
    model, so write its weights (language_model.* -> *) and text_config as a Gemma3ForCausalLM folder."""
    from safetensors import safe_open
    from safetensors.torch import save_file
    out = hf_dir + "-text"
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(hf_dir, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    weight_map = {}
    for shard in sorted(f for f in os.listdir(hf_dir) if f.endswith(".safetensors")):
        with safe_open(os.path.join(hf_dir, shard), "pt") as f:
            tensors = {k[len("language_model."):]: f.get_tensor(k) for k in f.keys() if k.startswith("language_model.")}
        if tensors:
            save_file(tensors, os.path.join(out, shard), metadata={"format": "pt"})
            weight_map.update(dict.fromkeys(tensors, shard))
        del tensors
    with open(os.path.join(out, "model.safetensors.index.json"), "w", encoding="utf-8") as f:
        json.dump({"metadata": {}, "weight_map": weight_map}, f)
    for name in os.listdir(hf_dir):
        if name.startswith(("tokenizer", "special_tokens", "added_tokens", "generation_config")):
            shutil.copy(os.path.join(hf_dir, name), out)
    text = dict(cfg["text_config"], architectures=["Gemma3ForCausalLM"], model_type="gemma3_text")
    text.setdefault("torch_dtype", cfg.get("torch_dtype", "bfloat16"))
    with open(os.path.join(out, "config.json"), "w", encoding="utf-8") as f:
        json.dump(text, f)
    return out


def add_rope_scaling(ct2_dir, hf_dir):
    """The engine's CTranslate2 (4.7.1) converts Gemma 3 without its rope_scaling, which transformers applies to the
    full-attention layers: linear, factor 8 for MiLMMT 4B, which then cut lines short (chrF 55.3 against 62.8 on 280
    FLEURS lines; CTranslate2 4.9.2's converter keeps it). The runtime reads a per-layer rotary_scaling_type and
    rotary_scaling_factor, so add them to model.bin (the layout of ctranslate2's specs/model_spec.py _serialize) when
    it has none. Into a temp file renamed when complete, and only with room for that copy plus 1 GB on the disk. True
    if it changed the file."""
    with open(os.path.join(hf_dir, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f).get("text_config", {})  # the 1B has none: text only, no scaling
    scale = cfg.get("rope_scaling") or {}
    if scale.get("rope_type") != "linear":
        return False
    add = {}
    for i, kind in enumerate(cfg["layer_types"]):  # Linear on every layer, factor 1 on the local ones
        att = f"decoder/layer_{i}/self_attention/rotary_scaling_"
        add[att + "type"] = b"\x01" + struct.pack("<I", 1) + b"\x00"  # int8, 1 byte: RotaryScalingType.Linear
        add[att + "factor"] = b"\x00" + struct.pack("<If", 4, scale["factor"] if kind == "full_attention" else 1)
    path, tmp = os.path.join(ct2_dir, "model.bin"), os.path.join(ct2_dir, "model.bin.tmp")
    with open(path, "rb") as f:
        def num(fmt):
            return struct.unpack("<" + fmt, f.read(struct.calcsize(fmt)))[0]

        if num("I") != 6:  # binary version: the layout read here is version 6's
            return False
        f.seek(num("H"), 1)  # spec name
        f.seek(4, 1)  # spec revision
        head, count = f.tell(), num("I")
        for _ in range(count):
            if f.read(num("H"))[:-1].decode("utf-8") in add:
                return False
            f.seek(4 * num("B") + 1, 1)  # shape, dtype
            f.seek(num("I"), 1)  # data
        end = f.tell()
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)  # left by a stop mid-copy
    if shutil.disk_usage(ct2_dir).free < end + (1 << 30):  # never fill the disk
        print(f"SubtitleDisplayPlugin: no room on the disk to add {os.path.basename(ct2_dir)}'s RoPE scaling")
        return False
    print(f"SubtitleDisplayPlugin: adding {os.path.basename(ct2_dir)}'s RoPE scaling (once)")
    try:
        with open(path, "rb") as f, open(tmp, "wb") as out:
            out.write(f.read(head) + struct.pack("<I", count + len(add)))
            f.seek(4, 1)
            while f.tell() < end:
                chunk = f.read(min(end - f.tell(), 1 << 24))
                if not chunk:
                    raise EOFError(path)
                out.write(chunk)
            for name, rest in add.items():  # rank-0 values: name, rank 0, then dtype, byte count and value
                out.write(struct.pack("<H", len(name) + 1) + name.encode("utf-8") + b"\x00\x00" + rest)
            out.write(f.read())  # the aliases
            out.flush()
            os.fsync(out.fileno())  # on disk before the rename: model.bin is never converted again
        os.replace(tmp, path)
    except BaseException:  # a full disk, a cut-off model.bin, model.bin in use: no 4 GB leftover
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    return True


def milmmt_prompt(src, trg, text):
    """MiLMMT's prompt, built by the engine's own code when available."""
    try:
        from Models.TextTranslation import texttranslate_milmmt as m
        return m.build_prompt(m._resolve_language(src)[1], m._resolve_language(trg)[1], text)
    except Exception:
        s, t = _LANGUAGE_NAMES.get(src, src), _LANGUAGE_NAMES.get(trg, trg)
        return f"Translate this from {s} to {t}:\n{s}: {text}\n{t}:"


_STAYS = "ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶะาำๅະາຳ"  # small kana, Thai and Lao vowels: with the letter before
_LEADS = "เแโใไເແໂໃໄ\N{KHMER SIGN COENG}\N{MYANMAR SIGN VIRAMA}"  # these belong to the letter after them


def can_end(a, b):
    """Whether a row may end between the letters a and b of one word: not before a mark or end punctuation, not after
    an opening bracket, not between two plain ASCII characters (an English word, a number)."""
    before = unicodedata.category(b)
    return not (before[0] == "M" or before in ("Lm", "Pe", "Pf", "Po") or b in _STAYS
                or unicodedata.category(a) in ("Pi", "Ps") or a in _LEADS or (a.isascii() and b.isascii()))


def fit_pieces(word, width, measure):
    """A word in pieces that fit in `width`: Japanese, Chinese and Thai write a whole sentence without a space."""
    pieces = []
    while len(word) > 1 and measure(word) > width:
        lo, hi = 1, len(word) - 1
        while lo < hi:  # the longest start that fits, or one letter
            mid = (lo + hi + 1) // 2
            if measure(word[:mid]) <= width:
                lo = mid
            else:
                hi = mid - 1
        cut = next((i for i in range(lo, lo // 2, -1) if can_end(word[i - 1], word[i])), lo)
        pieces.append(word[:cut])
        word = word[cut:]
    return pieces + [word]


def roll_up(finals, live, anchor, max_lines, width, measure):
    """YouTube live-caption roll-up: all text flows as one stream, lines fill up and scroll off the top.
    Wrapping always restarts at `anchor` (final text, where in it) = the first letter of the top line, so lines
    already on screen never re-wrap; the anchor only moves to a line start (scroll) or resets when its line
    expires. Returns (lines to show, new anchor)."""
    key, skip = anchor if anchor and anchor[0] in finals else (None, 0)
    start = finals.index(key) if key is not None else 0
    lines = []  # of words: (word, which final, or None: the live text, where in it the word starts)
    for i, text in [*enumerate(finals)][start:] + [(None, live or "")]:
        for m in re.finditer(r"\S+", text[skip:]):
            word, at = m[0], skip + m.start()
            if lines and measure(" ".join([w for w, _, _ in lines[-1]] + [word])) <= width:
                lines[-1].append((word, i, at))
                continue
            for piece in fit_pieces(word, width, measure):
                lines.append([(piece, i, at)])
                at += len(piece)
        skip = 0
    # scroll finished lines away; a line starting in the live text can't anchor (that text still changes)
    while len(lines) > max_lines and lines[1][0][1] is not None:
        lines.pop(0)
    anchor = (finals[lines[0][0][1]], lines[0][0][2]) if lines and lines[0][0][1] is not None else None
    return [" ".join(w for w, _, _ in line) for line in lines[-max_lines:]], anchor


class Original(str):
    """A row drawn small: the spoken line above its translation (the app's Show original), or the scroll hint."""


def fit_end(text, width, measure):
    """The end of `text` that fits in `width`, after "…" if cut: the newest words of a long spoken line."""
    if measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:  # the shortest cut that fits
        mid = (lo + hi) // 2
        if measure("…" + text[mid:]) <= width:
            hi = mid
        else:
            lo = mid + 1
    return "…" + text[lo:]


_RTL = re.compile("[֐-ࣿיִ-﷿ﹰ-﻿]")  # Hebrew and Arabic letters
_LETTERS = "\\w\\s֑-ׇؐ-ًؚ-ٰٟۖ-ۭ"  # letters, spaces and their vowel marks
_PUNCT = f"[^{_LETTERS}]*"
# The middle ends at the last letter: a lazy (.*?) rescanned the end punctuation from every letter (seconds on "!!!...")
_EDGES = re.compile(f"^({_PUNCT})((?:.*[{_LETTERS}])?)({_PUNCT})$", re.S)
_ON_NUMBER = "#$%°‰₪€£¥¢"  # signs that stay on their number's side ("50%", "$5"; bidi rule W5)


def _flip(m):  # a piece's end punctuation moved to its other side, but not a sign that belongs to a number
    lead, core, end = m[1], m[2], m[3]
    if core[:1].isdigit():
        keep = len(lead) - len(lead.rstrip(_ON_NUMBER))
        lead, core = lead[:len(lead) - keep], lead[len(lead) - keep:] + core
    if core[-1:].isdigit():
        keep = len(end) - len(end.lstrip(_ON_NUMBER))
        core, end = core + end[:keep], end[keep:]
    return end + core + lead


def visual_order(line):
    """A line's pieces in shown order, left to right: the line itself, or for a right-to-left line (its first letter
    Hebrew or Arabic, or at least half its letters) its words from last to first, each with its end punctuation moved
    to its left. Runs of left-to-right words (Latin, numbers) stay one piece. The overlay draws each piece on its own:
    Windows orders the letters inside a piece, but given a whole line, lays it out left to right (or word by word, in a
    font without Hebrew or Arabic, where Tk splits the line by font), so the words and punctuation came out in the
    wrong order. The share of letters covers a wrapped row of a Hebrew caption that starts with a Latin word."""
    # Not the full Unicode bidi algorithm (brackets aren't mirrored; a left-to-right line keeps an
    # embedded right-to-left phrase's words in typed order; "ה-iPhone" stays one piece in typed order). Enough for
    # whole Hebrew or Arabic captions.
    letters = re.findall(r"[^\W\d_]", line)
    rtl = sum(map(bool, map(_RTL.match, letters)))
    if not letters or not (_RTL.match(letters[0]) or 2 * rtl >= len(letters)):
        return [line]
    runs = []
    for word in line.split():  # a word of only punctuation stays its own piece
        if runs and re.search(r"\w", word) and re.search(r"\w", runs[-1]) and not _RTL.search(word + runs[-1]):
            runs[-1] += " " + word
        else:
            runs.append(word)
    return [_EDGES.sub(_flip, run) for run in reversed(runs)]


# A whole phrase (1-40 chars) said 3+ times in a row, separated by spaces/punctuation.
# Needs a separator so normal words ("book") are untouched; 2x ("hello hello") is left alone.
# Bounded lengths keep the regex fast on long looping hallucinations.
# Not inside a number ("1,000,000,000", "1 000 000 000" and "3.3.3" are no loops), unless it goes on: "20,20,20,20,20,20,20".
_REPEAT = re.compile(r"\b(\w.{0,39}?)(?:(?:(?!(?<=\d)(?:[,.]\d|\s000\b))[\s,.!?、。…]{1,3}\1\b){2,}"
                     r"|(?:[\s,.!?、。…]{1,3}\1\b){6,})", re.IGNORECASE)


# Source lines that are only Japanese filler sounds ("うううう", "なんか", "えーっと").
# Translators turn these into junk like "Oh, my God.", so they are not shown at all.
# No word made only of the [...] sounds ("うーん"): two ways to match it backtracks exponentially (CodeQL py/redos).
# A line where one of four real words stands alone is kept (いいえ, いえ: no; いい: good; おい: hey). ええ and うん are
# "yes" too, but mostly a listener's hum: they still go.
_FILLER = re.compile(
    r"^(?!(?:.*[\s、。!！?？…・])?(?:いいえ|いえ(?:いえ)?|いい|おい)(?:[\s、。!！?？…・]|$))(?:[\sあいうえおぁぃぅぇぉんーっ〜~、。!！?？…・]|なんか|えーっと|えっと|えーと|あの|その|まあ|ほら)*$")


# Whole-line sound events Whisper writes in Japanese -> YouTube-style tags (shown instead of a translation).
_SOUND_TAGS = [
    (re.compile(r"^[\s(（【\[]*(?:爆?笑|[あア]?(?:は|ハ){2,}|(?:ふ|フ){2,}|[wｗ]{3,})[\s)）】\]!！?？…。、ー〜]*$"), "[laughs]"),
    (re.compile(r"^[\s(（【\[]*(?:♪|♫|🎵|音楽|BGM|〜|~)+[\s)）】\]]*$"), "[music]"),
    # 8888 = パチパチ. {3,}+ is possessive: plain {3,} inside (...)+ splits a long run of 8s every possible way
    # before failing ("888...8。"), and freezes the engine for minutes
    (re.compile(r"^[\s(（【\[]*(?:拍手|8{3,}+|８{3,}+)+[\s)）】\]!！]*$"), "[applause]"),
]
_TAGS = {tag for _, tag in _SOUND_TAGS}


def sound_tag(source_text):
    text = (source_text or "").strip()
    for pattern, tag in _SOUND_TAGS:
        if text and pattern.match(text):
            return tag
    return None


def is_filler(source_text):
    return bool(source_text) and bool(_FILLER.match(source_text.strip()))


# YouTube-outro phrases Whisper tacks onto the end of real speech ("... ご視聴ありがとうございました",
# "この動画は、ご覧いただきありがとうございます").
# Whole-line versions are dropped by fake-lines.txt; this strips them from the end of a longer line,
# together with a sign-off opener when that is all that precedes it ("それでは、ご視聴..." -> "", not "Well then...").
# (?<!...): a run of spaces or 、 is tried from its start only, not from each of its characters (seconds on a long run).
_OUTRO = re.compile(
    r"(?:^\s*(?:それでは|それじゃあ?|では|じゃあ|ということで|さて|はい))?(?<![\s、。,.!！])[\s、。,.!！]*(?:(?:(?:この|今回の)?動画(?:を|は)?[\s、,]*)?(?:最後まで)?(?:ご視聴|ご覧)(?:いただき|頂き|頂いて|いただいて|くださり|下さり)?(?:本当に)?ありがとうございま(?:した|す)"
    r"|チャンネル登録(?:を)?(?:よろしく)?お願い(?:します|いたします)|(?:また)?次(?:回)?の動画でお会いしましょう)[\s、。,.!！]*$")


def strip_outro(source_text):
    text = source_text or ""
    while True:
        stripped = _OUTRO.sub("", text)
        if stripped == text:
            return text
        text = stripped


def _line_key(text):
    return re.sub(r"[\W_]+", "", (text or "").casefold())  # case, spaces and punctuation don't matter


def load_fake_lines(*paths):
    """fake-lines.txt (and the engine's own ignorelist.txt): whole lines Whisper makes up during silence."""
    keys = set()
    for path in paths:
        try:
            with open(path, encoding="utf-8-sig") as f:  # Notepad may save it with a BOM
                keys.update(_line_key(line) for line in f if not line.lstrip().startswith("#"))
        except (OSError, UnicodeDecodeError):  # saved as ANSI or Shift-JIS: skipped, not a plugin that fails to load
            pass
    keys.discard("")
    return keys


FAKE_LINES = load_fake_lines(*(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", *name)
                               for name in (("app", "fake-lines.txt"), ("ignorelist.txt",))))


# Subtitle credits Whisper learned from videos and prints during silence, anywhere in a line: "Subtitles by the
# Amara.org community" (in many languages), "Субтитры сделал DimaTorzok", "Редактор субтитров А.Семкин",
# "请不吝点赞 订阅 转发 打赏支持明镜与点点栏目", "优优独播剧场——YoYo Television Series Exclusive".
_FAKE_PARTS = ("amaraorg", "dimatorzok", "редакторсубтитров", "明镜与点点", "明鏡與點點", "yoyotelevisionseries")


def is_fake(source_text):
    key = _line_key(source_text)
    return key in FAKE_LINES or any(part in key for part in _FAKE_PARTS)


def is_char_loop(source_text):
    """Whisper junk like '顔顔顎顔顤顔': a single character makes up most of the line, and also of its letters alone
    ("No...", "行けーーーー！" and "Mm-hmm." are real; a line without letters goes by the first). Digits repeat in real
    numbers ("1,000"), so those need a very long line."""
    chars = [c for c in (source_text or "") if not c.isspace()]
    letters = [c for c in chars if c.isalnum() and c != "ー"] or chars
    if len(chars) < 4 or max(Counter(chars).values()) / len(chars) <= 0.5:  # one pass, not one per character
        return False
    top, n = Counter(letters).most_common(1)[0]
    return n / len(letters) > 0.5 and (not top.isdigit() or len(letters) >= 20)


_WORD = "0-9A-Za-zÀ-ɏЀ-ӿ"  # letters of the languages that put spaces between words (Latin, Cyrillic)


GLOSSARY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "glossary.txt")


def load_glossary(path):
    """glossary.txt: 'term = replacement' lines, swapped in before translation, in any case. Longest first
    (兎田ぺこら before ぺこら). A term that starts or ends with a Latin/Cyrillic letter only matches whole words there
    (AWS, not the "aws" in "laws"); Japanese, Chinese and Korean have no spaces, so they match anywhere."""
    try:
        with open(path, encoding="utf-8-sig") as f:  # Notepad may save it with a BOM
            pairs = dict(line.split("=", 1) for line in f if "=" in line and not line.lstrip().startswith("#"))
    except (OSError, UnicodeDecodeError):  # else it fails again on every line, and nothing is translated
        return None
    pairs = {k.strip().lower(): v.strip() for k, v in pairs.items() if k.strip()}
    if not pairs:
        return None
    word = re.compile(f"[{_WORD}]")
    pattern = re.compile("|".join((f"(?<![{_WORD}])" if word.match(k[0]) else "") + re.escape(k) +
                                  (f"(?![{_WORD}])" if word.match(k[-1]) else "")
                                  for k in sorted(pairs, key=len, reverse=True)), re.IGNORECASE)
    return lambda text: pattern.sub(lambda m: pairs.get(m.group(0).lower(), m.group(0)), text)  # .get: Unicode folds a few letters differently


def your_words(who, text):
    """The app's Your words in `text`: re-read on the next line after a change, no restart. `who` (the translator, or the
    plugin when nothing is translated) holds the loaded file."""
    try:
        mtime = os.path.getmtime(who.glossary_file)
    except OSError:
        mtime = None
    if mtime != who.glossary_mtime:
        who.glossary_mtime, who.glossary = mtime, load_glossary(who.glossary_file)
    return who.glossary(text) if who.glossary else text


# Where a sentence ends: after 。！？, after Japanese or Chinese with !, ? or !? (not before a closing quote, nor before
# って or と言, which say that it was one), and after .!?… and a space
_SENTENCE_END = re.compile(r"(?:(?<=[。！？])|(?<=[^\x00-\x7f][!?])|(?<=[^\x00-\x7f][!?]{2}))"
                           r"(?![。！？!?）)”’»\"\s]|って|と[言思聞い])"
                           r"|(?<=[。！？.!?…])\s+(?=\S)")
# A point that ends no sentence: after one letter ("U.S.", "z.B."), a title, or a date's number ("3. Oktober", not "3-1.").
# Not "Gen.": a German sentence can end in it (a gene)
_ABBREV = re.compile(r"\b(?:[^\W\d_]|(?<!-)\d{1,2}|No|Nr|Mt|Mrs?|Ms|Dra?|St|Sra?|Prof|Jr|vs|Capt|Sgt|Lt|Col|Gov|Rev)\.$")
_NUMBER_NEXT = re.compile(r"\b(?:nr|ca|kl)\.$")  # only before a number ("kl. 8"): Vietnamese has sentences ending in "ca"
SHORT_SENTENCE = 6  # letters; a shorter one ("はい。", "Yes.") stays with the next: alone, NLLB makes things up


def sentences(text):
    """The sentences of a line, for NLLB: given several at once, it mostly translates one or two and drops the rest."""
    starts = [0]
    for end in _SENTENCE_END.finditer(text):
        part = text[starts[-1]:end.start()].strip()
        quoting = any(part.count(a) > part.count(b) for a, b in ("「」", "『』"))
        small = text[end.end():end.end() + 1].islower()  # "I think... we should go": still the same sentence
        numbered = text[end.end():end.end() + 1].isdigit() and _NUMBER_NEXT.search(part)
        if len(part) >= SHORT_SENTENCE and not (quoting or small or numbered or _ABBREV.search(part)):
            starts.append(end.end())
    if len(starts) > 1 and len(text[starts[-1]:].strip()) < SHORT_SENTENCE:
        starts.pop()
    return [text[a:b].strip() for a, b in zip(starts, starts[1:] + [None])]


def tidy_english(text):
    """LFM2 sometimes answers in lowercase or with a subtitle dash ('- i know.'); fix that."""
    text = re.sub(r"^(?:\s|[-–—](?!\d))+", "", text or "")  # not the minus of "-5 degrees"
    text = re.sub(r"\bi\b", "I", text)
    return text[:1].upper() + text[1:]


# "uh"/"uhm" as a word: a filler in every caption language that writes it (not "um": Portuguese "one")
_UH = re.compile(r"(?:,\s*)?(?<!-)\b[Uu]h+m?\b(?=[\s,.!?]|$)")  # not the end of "uh-uh" ("no")
# A space before punctuation, or punctuation in front of a line; not the point of ".5" or ".NET", nor "...and then"
_STRAY = re.compile(r"^(?:[,.](?![\d.]|[A-Z]{2})|[-–—](?=\s))\s*|\s+(?=[,.!?](?!\d|[A-Z]{2}))")


def collapse_repeats(text):
    """'first, first, first, first' -> 'first'. Whisper sometimes loops a phrase many times.
    Fillers go too: 'Well, uh, well' -> 'Well, well'. So does a subtitle dash NLLB puts in front: '- The staff' -> 'The staff'."""
    prev = None
    while prev != text:
        prev, text = text, _REPEAT.sub(r"\1", text)
    cut = _STRAY.sub("", re.sub(r"\s{2,}", " ", _UH.sub("", text)).strip(" ,、"))
    if not cut.strip(" ,.!?"):
        return text.strip(" ,、")
    return cut[0].upper() + cut[1:] if text[:1].isupper() else cut


def agreed_start(a, b, hold=0):
    """The start of draft b that the draft before it, a, agrees on, ending at a word's end (anywhere in CJK text),
    less its last `hold` words. Case and punctuation don't count: Whisper changes them as it hears more
    ("good evening." -> "Good evening, all")."""
    ka = [(c.casefold(), i) for i, c in enumerate(a) if c.isalnum()]
    kb = [(c.casefold(), i) for i, c in enumerate(b) if c.isalnum()]
    n = 0
    while n < min(len(ka), len(kb)) and ka[n][0] == kb[n][0]:
        n += 1

    def word_end(s, k, n):
        i = k[n - 1][1] + 1
        return i == len(s) or not (s[i].isalnum() or s[i] in "'’-") or ord(s[i - 1]) >= 0x2E80 or ord(s[i]) >= 0x2E80

    def back(n):
        while n and not (word_end(a, ka, n) and word_end(b, kb, n)):
            n -= 1
        return n

    n = back(n)
    for _ in range(hold):
        n = back(n - 1) if n else 0
    return b[:kb[n - 1][1] + 1].strip() if n else ""


EARLY_FINAL_AFTER = 0.10  # s of silence before Whisper's final pass starts (the engine waits for its full pause); 0 = off
EARLY_FINAL_STARTED = []


def early_final():
    """Start Whisper's final pass after EARLY_FINAL_AFTER s of silence, not the engine's full pause (bench: finished
    lines about 70 ms sooner, same text). When the pause ends with the same audio, the engine's own final pass takes
    the ready result; if speech goes on, the early one is dropped. On the GPU, and on the CPU without drafts (bench,
    with short_window: English ~0.5 s sooner). It patches engine internals, so an engine that doesn't match leaves it
    off. Results stay in memory."""
    import hashlib
    import sys

    import numpy as np

    for _ in range(1200):  # the engine imports Whisper when it loads the model
        rec, fw = sys.modules.get("audio_processing_recording"), sys.modules.get("Models.STT.faster_whisper")
        if hasattr(rec, "AudioProcessor") and hasattr(fw, "FasterWhisper"):
            break
        time.sleep(0.5)
    else:
        return
    import audio_tools
    import settings
    g = settings.GetOption
    dev = g("ai_device")
    # the CPU only without drafts: there a pass takes all the cores, and drafts already keep them busy
    if not EARLY_FINAL_AFTER or g("stt_type") != "faster_whisper" or not (dev == "cuda" or dev == "cpu" and not g("realtime")):
        return
    rec_cls, fw_cls = rec.AudioProcessor, fw.FasterWhisper
    orig_tr, orig_cb = fw_cls.transcribe, rec_cls._callback_locked
    memo, lock, last = {}, threading.Lock(), {}

    def key(model, audio, kw):
        return id(model), hashlib.blake2b(np.ascontiguousarray(audio).tobytes(), digest_size=16).digest(), repr(sorted(kw.items()))

    def transcribe(self, audio_sample, *a, **kw):
        if a or not isinstance(audio_sample, np.ndarray):
            return orig_tr(self, audio_sample, *a, **kw)
        last["model"], last["kw"] = self, kw
        with lock:
            slot = memo.pop(key(self, audio_sample, kw), None)
        if slot is not None and slot[0].wait(10) and slot[1] is not None:
            return slot[1]
        return orig_tr(self, audio_sample, **kw)

    def run_early(r, frames):
        """The recorder's flush (resample, normalize, cut silence) and the worker's WAV-to-array step, early."""
        if g("denoise_audio") or g("vad_on_full_clip"):
            return  # they change the final audio after the flush
        data = b"".join(frames)
        if r.needs_sample_rate_conversion:
            data = audio_tools.resample_audio(data, r.recorded_sample_rate, r.default_sample_rate, target_channels=1,
                                              input_channels=r.input_channel_num).tobytes()
        if g("normalize_enabled") and len(data) >= r.block_size_samples:
            data = audio_tools.convert_audio_datatype_to_float(np.frombuffer(data, np.int16))
            data, _ = audio_tools.normalize_audio_lufs(data, r.default_sample_rate, g("normalize_lower_threshold"),
                                                       g("normalize_upper_threshold"), g("normalize_gain_factor"), verbose=False)
            data = audio_tools.convert_audio_datatype_to_integer(data, np.int16)
        if g("silence_cutting_enabled"):
            arr = np.frombuffer(data, np.int16) if isinstance(data, bytes) else data
            if len(arr) >= r.block_size_samples:
                data = audio_tools.remove_silence_parts(arr, r.default_sample_rate, silence_offset=g("silence_offset"),
                                                        max_silence_length=g("max_silence_length"),
                                                        keep_silence_length=g("keep_silence_length"), verbose=False)
        data = data.tobytes() if isinstance(data, np.ndarray) else data
        if not data:
            return
        # the worker's convert_audio for 16 kHz mono int16, without its pydub call (two at once break it)
        audio = np.frombuffer(data, np.int16).astype(np.float32) / 32768.0
        model, kw = last["model"], last["kw"]
        k, slot = key(model, audio, kw), [threading.Event(), None]
        with lock:
            memo[k] = slot
            while len(memo) > 8:
                memo.pop(next(iter(memo)))
        try:
            slot[1] = orig_tr(model, audio, **kw)
        finally:
            slot[0].set()

    def quiet(r, frames):
        try:
            run_early(r, frames)
        except Exception:  # noqa: BLE001 - the engine's own final pass runs as before; no traceback, it may quote a line
            pass

    def callback_locked(self, *a, **k):
        res = orig_cb(self, *a, **k)
        try:  # under the recorder's lock, so frames and start_time agree
            if self.frames and last and time.time() - self.start_time >= EARLY_FINAL_AFTER \
                    and getattr(self, "_early_final", None) != self.start_time:
                self._early_final = self.start_time
                threading.Thread(target=quiet, args=(self, list(self.frames)), daemon=True).start()
        except Exception:  # noqa: BLE001 - never stop captions
            pass
        return res

    fw_cls.transcribe, rec_cls._callback_locked = transcribe, callback_locked


SHORT_WINDOW = 1000  # CPU only: mel frames (1000 = 10 s) Whisper sees after a line, not the line padded to 30 s


def short_window():
    """On the CPU, Whisper's window is the line plus SHORT_WINDOW frames, not the line padded to 30 s, so its encoder
    does a third of the work (bench, Whisper small on 8 cores: English on screen ~1 s sooner, same shown errors).
    Only while transcribing: language detection keeps 30 s. Not on the GPU: there the pass is quick already, and
    turbo makes up text on a window this short (bench, clip + 1 s)."""
    import sys

    for _ in range(1200):  # the engine imports Whisper when it loads the model
        fwt = sys.modules.get("faster_whisper.transcribe")
        if hasattr(fwt, "WhisperModel"):  # fully imported
            break
        time.sleep(0.5)
    else:
        return
    import settings
    if settings.GetOption("ai_device") != "cpu" or settings.GetOption("stt_type") != "faster_whisper":
        return
    orig = fwt.pad_or_trim

    def pad_or_trim(array, length=3000, **kw):
        if sys._getframe(1).f_code.co_name == "generate_segments":
            n = array.shape[kw.get("axis", -1)]
            length = min(length, n + n % 2 + SHORT_WINDOW)  # an even length, like the 30 s window
        return orig(array, length, **kw)

    fwt.pad_or_trim = pad_or_trim


# AMD and Intel GPUs (plugin setting whisper_vulkan): Whisper large-v3-turbo runs in hushwhisper.exe, whisper.cpp
# v1.9.6 with Vulkan, beside the engine. It loads the model once and answers on its own stdin and stdout: no port, no
# file written. If it doesn't start, stops answering or is too slow, the engine's own Whisper loads on the CPU, as in
# CPU mode.
RUNNER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".cache", "hushwhisper")
RUNNER_EXE = os.path.join(RUNNER_DIR, "hushwhisper.exe")
RUNNER_MODEL = os.path.join(RUNNER_DIR, "ggml-large-v3-turbo-q8_0.bin")
RUNNER_START = 120  # s to load the model
RUNNER_WAIT = 60  # s for one line, temperature fallback included (bench on a Radeon 780M: at most 10.6 s)
# Most tokens of text for a line: 40, and 20 for each second of sound. With no limit Whisper could loop on a scrap of
# sound: live, 0.4 s of it kept a Radeon 780M busy for 4-9 s while the next lines waited. The app's languages need at
# most 14 tokens a second. Keep it over 32: whisper.cpp looks for loops only in longer texts.
RUNNER_TOKENS, RUNNER_TOKENS_PER_S = 40, 20
# Encoder window in 20 ms steps for lines that fit in it with 1.5 s to spare; longer lines get the whole 30 s (0).
# Live on a Radeon 780M, 1024 (20.5 s) put English lines on screen 0.2-0.5 s sooner than 30 s, no later than CPU
# mode's, at 24.6% CER on shown lines against 21.9% (CPU mode: 34.9%).
RUNNER_AUDIO_CTX = 1024
# A graphics card too slow for live captions: once 6 of the last 8 lines each took the runner over 1.5 s, Whisper
# moves to the CPU for the rest of the run. A line with the whole window counts at 1024/1500 of its time (the encoder,
# most of a pass, grows with the window). A Radeon 780M takes about 0.7 s a line; up to 5 slow lines of 8 (temperature
# fallback on music or noise, up to 10.6 s) don't count against it. The translator has the same limit; NLLB on the CPU
# takes about 0.5 s a line live.
RUNNER_SLOW_MS = 1500
RUNNER_SLOW_LINES, RUNNER_SLOW_OF = 6, 8
# The translator (plugin_translation_fast_model lfm2_vulkan): Japanese<->English lines go to LFM2-350M-ENJP-MT in
# hushllama.exe, llama.cpp v1.1.1 with Vulkan, beside the engine on its own stdin and stdout as hushwhisper.exe. Other
# language pairs go to NLLB on the CPU, and so does every line once it fails to start, stops answering, answers wrong
# or is too slow (RUNNER_SLOW_MS).
LLAMA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".cache", "hushllama")
LLAMA_EXE = os.path.join(LLAMA_DIR, "hushllama.exe")
LLAMA_MODEL = os.path.join(LLAMA_DIR, "LFM2-350M-ENJP-MT-F16.gguf")
LLAMA_WAIT = 20  # s for one line (llama.cpp on a Radeon 780M: median 0.2 s, p90 0.7 s)


class Runner:
    """A program beside the engine that loads its model once, prints READY, then answers each request line with one
    line on its own stdin and stdout."""

    def __init__(self, cmd, wait):
        import subprocess
        self.lines = queue.Queue()
        self.ms = deque(maxlen=RUNNER_SLOW_OF)  # the program's own time for each of the last lines
        # stderr has only the libraries' logs; it goes nowhere, like the captions. It shares the engine's console (hidden),
        # so closing that console ends it with the engine.
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._read, daemon=True).start()
        if self._line(wait) != b"READY":
            self.stop()
            raise RuntimeError("no READY")

    def _read(self):
        for line in self.p.stdout:
            self.lines.put(line.rstrip(b"\r\n"))
        self.lines.put(None)  # it ended

    def _line(self, wait):
        try:
            return self.lines.get(timeout=wait)
        except queue.Empty:
            return None

    def _time(self, ms, text):
        """Notes a line's time, and stops a program too slow for live captions; that line's answer still counts."""
        self.ms.append(ms)
        if sum(m > RUNNER_SLOW_MS for m in self.ms) >= RUNNER_SLOW_LINES:
            print(f"SubtitleDisplayPlugin: {text} ({RUNNER_SLOW_LINES} of the last {RUNNER_SLOW_OF} lines over "
                  f"{RUNNER_SLOW_MS} ms)")
            self.stop()

    def stop(self):
        with contextlib.suppress(OSError):
            self.p.kill()
        self.p = None


class WhisperRunner(Runner):
    """hushwhisper.exe in place of faster-whisper's WhisperModel: the same transcribe() call, (segments, info) back.
    One line at a time (the engine's final pass and the early one can overlap). When it fails to answer it is stopped,
    and fallback() (it loads the engine's Whisper) takes that line and every later one. When it is too slow
    (RUNNER_SLOW_MS) it answers that line and is stopped, and fallback() takes the later ones."""

    def __init__(self, fallback):
        self.fallback, self.backup, self.lock = fallback, None, threading.Lock()
        super().__init__([RUNNER_EXE, RUNNER_MODEL], RUNNER_START)

    def transcribe(self, audio, **kw):
        with self.lock:
            if self.p is not None:
                try:
                    return self._ask(audio, kw)
                except Exception as e:  # noqa: BLE001 - any failure: the engine's own Whisper takes over
                    print_error(e)
                    self.stop()
            if self.backup is None:
                self.backup = self.fallback()
        # the first line on the CPU (the one that failed, or the next after a slow line) keeps the large-v3 log-prob
        # threshold (+0.3) on Whisper small; later lines get small's own
        return self.backup.transcribe(audio, **kw)

    def _ask(self, audio, kw):
        import types

        import numpy as np
        a = np.ascontiguousarray(audio, dtype="<f4")
        t = kw["temperature"]
        inc = t[1] - t[0] if isinstance(t, (list, tuple)) and len(t) > 1 else 0  # the engine's steps are even
        ctx = RUNNER_AUDIO_CTX if a.size + 24000 <= RUNNER_AUDIO_CTX * 320 else 0  # 320 samples a step
        cap = RUNNER_TOKENS + RUNNER_TOKENS_PER_S * a.size // 16000
        self.p.stdin.write(f"{a.size} {kw.get('language') or 'auto'} {inc:g} {float(kw['log_prob_threshold']):g} "
                           f"{float(kw['no_speech_threshold']):g} {kw['beam_size']} {cap} {ctx}\n"
                           .encode() + a.tobytes())
        self.p.stdin.flush()
        f = (self._line(RUNNER_WAIT) or b"").split(b" ")
        if f[0] != b"OK":
            raise RuntimeError("no answer")
        if len(f) != 4 + 4 * int(f[3]):
            raise RuntimeError("bad answer")
        segments = [types.SimpleNamespace(start=int(f[i]) / 100, end=int(f[i + 1]) / 100, no_speech_prob=float(f[i + 2]),
                                          text="" if f[i + 3] == b"-" else bytes.fromhex(f[i + 3].decode()).decode("utf-8", "ignore"))
                    for i in range(4, len(f), 4)]
        language = kw.get("language") or (None if f[2] == b"-" else f[2].decode())
        # the whole window is 1500 steps
        self._time(float(f[1]) * RUNNER_AUDIO_CTX / (ctx or 1500), "GPU Whisper too slow here")
        return segments, types.SimpleNamespace(language=language, language_probability=1.0 if kw.get("language") else None)


def vulkan_whisper():
    """Makes the engine's Whisper loader start WhisperRunner; if the runner can't start (no Vulkan driver, a file
    missing), the engine's own Whisper loads as before. Plugins start before the engine loads Whisper."""
    import sys
    cls = getattr(sys.modules.get("Models.STT.faster_whisper"), "FasterWhisper", None)
    if not hasattr(cls, "load_model"):
        return
    orig = cls.load_model

    def load_model(self, model, device="cpu", compute_type="float32", cpu_threads=0, num_workers=1, device_index=0):
        args = (model, device, compute_type, cpu_threads, num_workers, device_index)

        def fallback():
            print("SubtitleDisplayPlugin: GPU Whisper stopped; Whisper on the CPU from here")
            orig(self, *args)
            return self.model
        try:
            runner = WhisperRunner(fallback)
        except Exception as e:  # noqa: BLE001 - CPU mode
            print_error(e)
            print("SubtitleDisplayPlugin: GPU Whisper did not start; Whisper on the CPU")
            return orig(self, *args)
        self.loaded_model_size = "large-v3-turbo"  # the engine reads "-v3": log-prob threshold +0.3, as in the bench
        self.model = runner
        print("SubtitleDisplayPlugin: Whisper large-v3-turbo on the GPU (Vulkan)")

    cls.load_model = load_model


class LlamaRunner(Runner):
    """LFM2 in hushllama.exe: translate() gives what PluginTranslator._lfm2_translate gives, or None for NLLB to take
    the line. After a failure, or once it is too slow (RUNNER_SLOW_MS; that line's answer still counts), it is stopped
    and gives None from then on. One line at a time: only the fast pass's single worker calls it."""

    def __init__(self):
        super().__init__([LLAMA_EXE, LLAMA_MODEL], RUNNER_START)

    def translate(self, text, trg):
        if self.p is None:
            return None
        # LFM2's chat template, as tokenizer.apply_chat_template(..., add_generation_prompt=True) writes it
        prompt = (f"<|startoftext|><|im_start|>system\n{_LFM2_PROMPTS[trg]}<|im_end|>\n"
                  f"<|im_start|>user\n{text}<|im_end|>\n<|im_start|>assistant\n")
        try:
            self.p.stdin.write(f"96 1.05 {prompt.encode().hex()}\n".encode())
            self.p.stdin.flush()
            f = (self._line(LLAMA_WAIT) or b"").split(b" ")
            if f == [b"ERR", b"too", b"long"]:  # this line only: the runner reads the next as usual
                return None
            # any other ERR too: a failed GPU pass (a broken driver fails every line), a bad request
            if f[0] != b"OK" or len(f) != 3:
                raise RuntimeError("no answer")
            out = "" if f[2] == b"-" else bytes.fromhex(f[2].decode()).decode("utf-8", "ignore")
            self._time(float(f[1]), "GPU translator too slow, NLLB on the CPU from here")
        except Exception as e:  # noqa: BLE001 - any failure: NLLB from here
            print_error(e)
            print("SubtitleDisplayPlugin: GPU translator stopped; NLLB on the CPU from here")
            self.stop()
            return None
        out = out.strip()
        return tidy_english(out) if trg == "eng_Latn" else out


AS_SAID = "as said"  # submit()'s src for a finished line that isn't translated: it only waits its turn


class PluginTranslator:
    """Translates inside the plugin when the engine sends untranslated text (profile `txt_translate: false`).

    The engine runs speech recognition and translation serially on one worker, so a ~1 s translation per
    sentence used to freeze the live line. Here the engine only transcribes, and plugin threads translate:
      - fast: the live-line draft and every final. milmmt4b = MiLMMT-4B via CTranslate2 (~0.6 s, best; live
        profile), milmmt = MiLMMT-1B (~0.25 s), nllb = NLLB-600M (~0.2 s, rougher; light profile), lfm2_vulkan =
        LFM2 on an AMD or Intel GPU for Japanese<->English (LlamaRunner) and NLLB for the rest. A final whose
        text equals a recent draft reuses that draft's translation.
      - upgrade (optional): re-translates each final before it shows (no quick draft that then changes). lfm2 =
        LFM2-350M-ENJP-MT (JA<->EN, ~0.8 s under load, 0.7 GB; light profile), milmmt4b = MiLMMT-4B int8
        (~0.6 s alone, 3.8 GB)
    """

    def __init__(self, show_live, show_final, upgrade_final, fast_device="cuda", upgrade=False, fast_model="milmmt",
                 upgrade_model="lfm2"):
        self.show_live, self.show_final, self.upgrade_final = show_live, show_final, upgrade_final
        self.fast_device = fast_device
        self.fast_model = fast_model or "milmmt"  # milmmt (bfloat16, 2.3 GB) | milmmt_int8 (0.9 GB, a bit slower) | milmmt4b | nllb | lfm2_vulkan
        self.milmmt = None  # MiLMMT CTranslate2 (tokenizer, generator)
        self.upgrade = upgrade
        self.ready = False  # the fast pass has loaded, or failed to: lines are being taken
        self.good_ready = False  # the good pass has loaded: until then no line waits for it that has a fast text
        self.upgrade_model = upgrade_model or "lfm2"  # lfm2 | milmmt4b
        self.cv = threading.Condition()
        # each line carries its source language from submit(): with spoken "Auto" it can change from line to line
        self.draft = None  # newest (seq, text, src) live-line draft; older ones are skipped
        self.finals = deque()  # (seq, text, src) finals waiting for the fast pass
        self.upgrades = deque()  # (seq, fast_text, text, src) finals waiting for the good pass
        self.showing = False  # a thread took lines off self.upgrades and hasn't shown them yet: no other shows a later one
        self.spoken = None  # spoken "Auto": the language Whisper heard last (else the profile's src_lang)
        self.recent = {}  # (text, src) -> translation of the last few drafts; ~half of finals equal the last draft
        self.inflight = None  # the (text, src) the draft worker is translating right now
        self.fast = None  # NLLB (tokenizer, translator)
        self.gpu = None  # LFM2 on an AMD or Intel GPU (LlamaRunner), with fast_model lfm2_vulkan, once it is ready
        self.gpu_start = None  # the thread that starts it
        self.lfm2 = None  # LFM2 (tokenizer, model, end-of-turn token ids)
        self.times = deque(maxlen=12)  # seconds per translated line (fast pass), for STATS_FILE
        # names and jargon in any spoken language: Kronii not "cronyism", スパチャ = Super Chat not "spa treat" (bench/mt, 2026-10-07)
        self.glossary_file = GLOSSARY_FILE
        self.glossary_mtime = None
        self.glossary = None
        threading.Thread(target=self._fast_loop, daemon=True).start()
        if upgrade:
            threading.Thread(target=self._good_loop, daemon=True).start()

    def submit(self, seq, text, final, src):
        if src != AS_SAID:
            text = your_words(self, text)
        with self.cv:
            if final:
                self.finals.append((seq, text, src))
                self.draft = None
            else:
                self.draft = (seq, text, src)
            self.cv.notify_all()

    def _languages(self):
        import settings
        return self.spoken or settings.GetOption("src_lang"), settings.GetOption("trg_lang")

    def _load_fast(self):
        try:
            import ctranslate2
            from transformers import AutoTokenizer
            if not os.path.exists(os.path.join(FAST_MODEL_DIR, "model.bin")):
                import downloader  # the engine's own downloader and mirrors
                from Models.TextTranslation import texttranslateNLLB200_CTranslate2 as nllb
                print("SubtitleDisplayPlugin: downloading NLLB-200 (~1.3 GB, first start only)")  # captions.ps1 normally did
                link = nllb.MODEL_LINKS["small"]
                downloader.download_extract(link["urls"], os.path.abspath(os.path.dirname(FAST_MODEL_DIR)), link["checksum"],
                                            title="Text Translation (NLLB200CT2)")
            cuda = self.fast_device == "cuda" and ctranslate2.get_cuda_device_count() > 0
            tokenizer = AutoTokenizer.from_pretrained(FAST_MODEL_DIR)
            translator = ctranslate2.Translator(FAST_MODEL_DIR, device="cuda" if cuda else "cpu",
                                                compute_type=gpu_compute_type(ctranslate2, "int8_float16") if cuda else "int8")
            return tokenizer, translator
        except Exception:
            print("SubtitleDisplayPlugin: fast translator unavailable, finals only")
            traceback.print_exc()
            return None

    def _load_milmmt(self, big=False, threads=2):
        hf_dir, ct2_dir = (MILMMT4B_HF_DIR, MILMMT4B_CT2_DIR) if big else (MILMMT_HF_DIR, MILMMT_CT2_DIR)
        first = not os.path.exists(os.path.join(ct2_dir, "model.bin"))
        try:
            if first:  # before the imports: they take seconds, and the engine says it is ready meanwhile
                with contextlib.suppress(OSError), open(PREPARING_FILE, "w"):
                    pass
            import ctranslate2
            from transformers import AutoTokenizer
            if first:
                from Models.TextTranslation import texttranslate_milmmt  # the engine's own downloader and mirrors
                name = os.path.basename(hf_dir)
                # captions.ps1 normally downloaded it: then this only checks the files (once)
                print(f"SubtitleDisplayPlugin: checking {name} (first start only)")
                if not texttranslate_milmmt.download_model(name, force_non_ui_dl=True):
                    raise RuntimeError(f"{name} download failed")
                print(f"SubtitleDisplayPlugin: converting {name} for CTranslate2 (first start only, a few minutes)")
                try:
                    src_dir = text_only(hf_dir) if big else hf_dir
                    files = [f for f in _MILMMT_FILES if os.path.exists(os.path.join(src_dir, f))]
                    # into a temp folder renamed when complete: a stop mid-conversion can't leave a half model.bin
                    ctranslate2.converters.TransformersConverter(src_dir, copy_files=files).convert(
                        ct2_dir + ".tmp", quantization="int8_bfloat16" if big else "bfloat16", force=True)
                    shutil.rmtree(ct2_dir, ignore_errors=True)
                    os.replace(ct2_dir + ".tmp", ct2_dir)
                finally:  # the text-only copy was only needed to convert; after a failure (a full disk) half a result is no use
                    shutil.rmtree(hf_dir + "-text", ignore_errors=True)
                    shutil.rmtree(ct2_dir + ".tmp", ignore_errors=True)
            try:  # also fixes copies converted before
                add_rope_scaling(ct2_dir, hf_dir)
            except Exception:  # a full disk, a missing config.json: it loads as it is
                print(f"SubtitleDisplayPlugin: couldn't check {os.path.basename(ct2_dir)}'s RoPE scaling")
                traceback.print_exc()
            cuda = self.fast_device == "cuda" and ctranslate2.get_cuda_device_count() > 0
            # Gemma-based: float16 overflows, so bfloat16 (or int8 weights with bfloat16 math) on the GPU,
            # and int8 weights with float32 math on GPUs older than RTX 30 (no bfloat16).
            compute = gpu_compute_type(ctranslate2, "int8_bfloat16" if big or self.fast_model == "milmmt_int8" else "bfloat16") if cuda else "int8"
            # The original folder's config.json tells transformers what the tokenizer is (the CTranslate2 copy's
            # config.json doesn't), so use it while it exists.
            tokenizer = AutoTokenizer.from_pretrained(hf_dir if os.path.isdir(hf_dir) else ct2_dir)
            # Two workers (shared weights): a finished sentence never waits for a live-line translation.
            generator = ctranslate2.Generator(ct2_dir, device="cuda" if cuda else "cpu", compute_type=compute,
                                              inter_threads=threads)
            return tokenizer, generator
        except Exception:
            print(f"SubtitleDisplayPlugin: MiLMMT{'-4B' if big else ''} translator unavailable")
            traceback.print_exc()
            return None
        finally:
            if first:
                with contextlib.suppress(OSError):
                    os.remove(PREPARING_FILE)
                if os.path.isdir(hf_dir + "-text"):  # still there: the model, or the error, held its 7 GB open until now
                    gc.collect()
                    shutil.rmtree(hf_dir + "-text", ignore_errors=True)

    def _milmmt_translate(self, text, src, trg, model=None):
        tokenizer, generator = model or self.milmmt
        ids = tokenizer(milmmt_prompt(src, trg, text), add_special_tokens=False)["input_ids"]
        result = generator.generate_batch([tokenizer.convert_ids_to_tokens(ids)], max_length=min(256, 2 * len(ids) + 16),
                                          sampling_topk=1, include_prompt_in_result=False,
                                          end_token=["<eos>", "<end_of_turn>"])
        return tokenizer.decode(result[0].sequences_ids[0], skip_special_tokens=True).strip()

    def _load_lfm2(self):
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
            mark = os.path.join(LFM2_DIR, "checked.txt")  # the commit whose files all matched, written only after that
            try:
                with open(mark, encoding="utf-8") as f:
                    checked = f.read()
            except OSError:
                checked = ""
            if checked != LFM2_REVISION:  # first start, a stopped download or check, or files from before the check
                if changed_files(LFM2_DIR, LFM2_SHA256):
                    from huggingface_hub import snapshot_download
                    print("SubtitleDisplayPlugin: downloading LFM2-350M-ENJP-MT (~0.7 GB, first start only)")
                    snapshot_download(LFM2_REPO, revision=LFM2_REVISION, local_dir=LFM2_DIR,
                                      allow_patterns=list(LFM2_SHA256))
                    bad = changed_files(LFM2_DIR, LFM2_SHA256)
                    if bad:
                        raise ValueError("LFM2 download differs from the pinned files: " + ", ".join(bad))
                with open(mark, "w", encoding="utf-8") as f:
                    f.write(LFM2_REVISION)
            cuda = self.fast_device == "cuda" and torch.cuda.is_available()
            tokenizer = AutoTokenizer.from_pretrained(LFM2_DIR)
            bf16 = cuda and torch.cuda.get_device_capability()[0] >= 8  # RTX 30+; older GPUs only emulate bfloat16
            model = AutoModelForCausalLM.from_pretrained(LFM2_DIR, dtype=torch.bfloat16 if bf16 else torch.float32)
            model = model.to("cuda" if cuda else "cpu").eval()
            stop = {tokenizer.eos_token_id, tokenizer.convert_tokens_to_ids("<|im_end|>")}
            return tokenizer, model, stop
        except Exception:
            print("SubtitleDisplayPlugin: LFM2 translator unavailable, keeping the NLLB lines")
            traceback.print_exc()
            return None

    def _lfm2_translate(self, text, trg):
        """Greedy decoding with repetition penalty 1.05, as a plain loop (less overhead than generate())."""
        import torch
        tokenizer, model, stop = self.lfm2
        messages = [{"role": "system", "content": _LFM2_PROMPTS[trg]}, {"role": "user", "content": text}]
        prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        ids = tokenizer(prompt, return_tensors="pt", add_special_tokens=False)["input_ids"].to(model.device)
        seen, out_ids = ids[0].clone(), []
        with torch.inference_mode():
            out = model(input_ids=ids, use_cache=True)
            for _ in range(96):
                logits = out.logits[0, -1].float()
                prev = logits[seen]
                logits[seen] = torch.where(prev > 0, prev / 1.05, prev * 1.05)
                token = int(logits.argmax())
                if token in stop:
                    break
                out_ids.append(token)
                step = torch.tensor([[token]], device=model.device)
                seen = torch.cat([seen, step[0]])
                out = model(input_ids=step, past_key_values=out.past_key_values, use_cache=True)
        text = tokenizer.decode(out_ids, skip_special_tokens=True).strip()
        return tidy_english(text) if trg == "eng_Latn" else text

    def _fast_translate(self, text, src):
        trg = self._languages()[1]
        if self.milmmt is not None:
            return self._milmmt_translate(text, src, trg)
        if self.gpu is not None and {src, trg} == {"jpn_Jpan", "eng_Latn"}:
            out = self.gpu.translate(text, trg)
            if out:  # None (failed, or this line refused) or empty: NLLB
                return out
        if self.fast is None or not (_NLLB_CODE.match(src or "") and _NLLB_CODE.match(trg or "")):
            return None
        tokenizer, translator = self.fast
        tokenizer.src_lang = src
        lines = [tokenizer.convert_ids_to_tokens(tokenizer.encode(s)) for s in sentences(text)]
        result = translator.translate_batch(lines, target_prefix=[[trg]] * len(lines), beam_size=2, no_repeat_ngram_size=3,
                                            repetition_penalty=1.1, max_decoding_length=96)
        out = [tokenizer.convert_tokens_to_ids(r.hypotheses[0][1:]) for r in result]  # without the target language token
        return " ".join(tokenizer.decode(ids, skip_special_tokens=True).strip() for ids in out).strip()

    def _fast_loop(self):
        started = time.time()
        if self.fast_model.startswith("milmmt"):
            self.milmmt = self._load_milmmt(big=self.fast_model == "milmmt4b")
            if self.milmmt:
                try:
                    self._milmmt_translate("こんにちは", "jpn_Jpan", "eng_Latn")  # warm up now, not on the first caption
                except Exception:
                    print("SubtitleDisplayPlugin: MiLMMT translator unavailable")  # the app looks for these words
                    traceback.print_exc()
                    self.milmmt = None
        if self.fast_model == "lfm2_vulkan":  # on its own thread: NLLB takes every line until it is ready
            self.gpu_start = threading.Thread(target=self._start_gpu, daemon=True)
            self.gpu_start.start()
        if self.milmmt is None:
            self.fast = self._load_fast()  # with the GPU translator too: other language pairs, and its fallback
        if self.fast or self.milmmt:
            name = "MiLMMT" if self.milmmt else "NLLB"
            print(f"SubtitleDisplayPlugin: live-line translator ({name}) ready ({time.time() - started:.0f} s)")
        self.ready = True
        if self.milmmt:
            # MiLMMT (~0.3 s) runs two workers: finals get their own, so they never queue behind a draft.
            threading.Thread(target=self._work_loop, args=(True, False), daemon=True).start()
            self._work_loop(False, True)
        else:
            self._work_loop(True, True)

    def _start_gpu(self):
        try:
            self.gpu = LlamaRunner()
            print("SubtitleDisplayPlugin: Japanese<->English translator LFM2 on the GPU (Vulkan)")
        except Exception as e:  # noqa: BLE001 - NLLB on the CPU
            print_error(e)
            print("SubtitleDisplayPlugin: GPU translator did not start; NLLB on the CPU")

    def _work_loop(self, take_finals, take_drafts):
        while True:
            try:
                self._work_one(take_finals, take_drafts)
            except Exception as e:  # an error showing one line must not end this thread: captions would stop for good
                print_error(e)

    def _work_one(self, take_finals, take_drafts):
        with self.cv:
            while not (take_finals and self.finals) and not (take_drafts and self.draft is not None):
                self.cv.wait()
            final = take_finals and bool(self.finals)
            seq, text, src = self.finals.popleft() if final else self.draft
            if not final:
                self.draft, self.inflight = None, (text, src)
            while final and self.inflight == (text, src):
                self.cv.wait()  # the draft worker is translating this exact text: reuse it, don't run it twice
            out = text if src == AS_SAID else self.recent.get((text, src))  # a draft too: Whisper often goes back to an earlier wording
        if out is None:
            try:
                started = time.time()
                out = self._fast_translate(text, src)
                self._record_time(time.time() - started)
            except Exception as e:
                print_error(e)
        if not final:
            with self.cv:
                if out:
                    self.recent[text, src] = out
                    if len(self.recent) > 4:
                        del self.recent[next(iter(self.recent))]
                self.inflight = None
                self.cv.notify_all()
        if final:
            late = []
            with self.cv:
                queued = self.upgrade  # read under the lock: the good pass may have just given up
                if queued:  # the good pass shows this line
                    self.upgrades.append((seq, out, text, src))
                    # Falling behind: older finals show their fast text (never skip one that has none). Not while
                    # another thread holds an earlier line: these would show above it (_good_loop catches up then).
                    # All of them while the good pass still loads or downloads (0.7 GB on Fast mode's first start);
                    # a line without a fast text then waits only until the next line, which it would hold back.
                    while not self.showing and len(self.upgrades) > 2 * self.good_ready and (
                            self.upgrades[0][1] or not self.good_ready and len(self.upgrades) > 1):
                        first = self.upgrades.popleft()
                        late.append((first[0], first[1] or first[2]))
                    if late:
                        self.showing = True
                    self.cv.notify_all()
                else:
                    while self.showing:  # _give_up is showing lines spoken before this one
                        self.cv.wait()
            if late:
                self._show_queued(late)
            if not queued:
                self.show_final(seq, out or text)  # no translation: show the source text
        elif out:
            self.show_live(seq, out)

    def _record_time(self, seconds):
        self.times.append(seconds)
        if len(self.times) >= 6:
            try:
                with open(STATS_FILE, "w", encoding="utf-8") as f:
                    f.write(f"{1000 * sorted(self.times)[len(self.times) // 2]:.0f}")
            except OSError:
                pass

    def _give_up(self):
        # The good pass didn't load: stop queueing finals for it. Finals already waiting show their fast text (or
        # their source text, if the fast pass failed on them too) instead of never appearing.
        with self.cv:
            while self.showing:  # the fast worker is showing an earlier line
                self.cv.wait()
            self.upgrade = False
            left = [(seq, fast_text or text) for seq, fast_text, text, _ in self.upgrades]
            self.upgrades.clear()
            self.showing = True  # a line spoken after these waits until they show (_work_one)
        self._show_queued(left)

    def _show_queued(self, lines):
        """Shows (seq, text) lines taken off self.upgrades, then lets the other thread take lines again."""
        for seq, text in lines:
            try:
                self.upgrade_final(seq, text)
            except Exception as e:  # an error showing one line must not drop the rest, or leave self.showing set
                print_error(e)
        with self.cv:
            self.showing = False
            self.cv.notify_all()

    def _good_loop(self):
        started = time.time()
        if self.upgrade_model == "milmmt4b":
            big = self._load_milmmt(big=True, threads=1)
            if big is None:
                return self._give_up()

            def translate(text, src):
                return self._milmmt_translate(text, src, self._languages()[1], model=big)
        else:
            self.lfm2 = self._load_lfm2()
            if self.lfm2 is None:
                return self._give_up()

            def translate(text, src):  # LFM2 is Japanese<->English only
                trg = self._languages()[1]
                return self._lfm2_translate(text, trg) if {src, trg} == {"jpn_Jpan", "eng_Latn"} else ""
        try:
            translate("こんにちは", "jpn_Jpan")  # load the model now, not on the first caption
            print(f"SubtitleDisplayPlugin: final-line translator ready ({time.time() - started:.0f} s)")
        except Exception:
            traceback.print_exc()
        with self.cv:
            self.good_ready = True
        while True:
            with self.cv:
                while not self.upgrades or self.showing:
                    self.cv.wait()
                seq, fast_text, text, src = self.upgrades.popleft()
                self.showing = True  # until this line shows, the fast worker shows none of the later ones
                behind = len(self.upgrades) >= 2 and bool(fast_text)  # falling behind: its fast text will do
            try:
                good = "" if behind or src == AS_SAID else translate(text, src)
            except Exception as e:
                print_error(e)
                good = ""
            self._show_queued([(seq, good or fast_text or text)])  # nothing better: the fast text, else the source


class SubtitleDisplayPlugin(Plugins.Base):
    supports_stable_streaming = True
    root = None
    label = None
    tkinter_thread = None
    update_queue = None
    close_requested = None

    current_intermediate_transcription = None
    # The app's Live line switch. Off, drafts still run but stay hidden: a finished line with a recent draft's
    # exact words reuses its translation (Balanced, bench: 4 lines in 10, each ~0.4 s sooner).
    cc_live = True

    transcription_keep_last = True
    transcription_limit = 3
    transcription_display_time = 15
    transcriptions = []
    transcription_times = None
    history = None  # the last HISTORY_LINES finished lines, for scrolling back (memory only)

    translator = None  # PluginTranslator, only when the engine itself doesn't translate
    _display_lock = None
    _seq = 0  # numbers every source text handed to the translator
    _final_cut = 0  # drafts at or below this seq belong to a sentence that already has a final
    _live_seq = 0  # seq of the draft on the live line
    _live_at = None  # when the last draft came in or was shown
    _drop_seq = 0  # finals at or below this seq were said before a pause: never shown

    style_mtime = None

    def _read_style(self):
        """The app's settings if app-settings.json changed since the last call, else None (also while unreadable:
        the app may be writing it; tried again next second)."""
        try:
            mtime = os.path.getmtime(APP_SETTINGS)
            if mtime == self.style_mtime:
                return None
            with open(APP_SETTINGS, encoding="utf-8-sig") as f:
                style = json.load(f)
        except (OSError, ValueError):
            return None
        self.style_mtime = mtime
        return style if isinstance(style, dict) else {}

    def tkinter_thread_func(self):
        def apply_style(style):
            # YouTube's caption options (the app's Caption style), missing or odd values -> YouTube's defaults
            def percent(key, default, low=0, high=100):
                try:
                    return min(max(float(style.get(key, default)), low), high) / 100
                except (TypeError, ValueError):
                    return default / 100

            def color(key, default):  # the see-through color itself would be invisible: shift it a hair
                c = CAPTION_COLORS.get(style.get(key), default)
                return "#FE00FE" if c.upper() == transparency_color.upper() else c

            self.cc_small_caps = style.get("captionFont") == "Small Capitals"  # all capitals a size smaller
            family = next((f for f in CAPTION_FONTS.get(style.get("captionFont"), CAPTION_FONTS["Proportional Sans-Serif"])
                           if f in families), "Arial")
            self.cc_font.configure(family=family, size=round(font_size * percent("captionSize", 100, 50, 400)
                                                             * (0.85 if self.cc_small_caps else 1)))
            self.cc_color = color("captionColor", font_color)
            self.cc_bar = color("captionBackgroundColor", default_bar)
            self.cc_box = color("captionWindowColor", "#080808")
            # Windows smooths the letters' edges against the see-through color: a hair off the bar color, so the
            # edges blend into the bar as on YouTube (with the profile's magenta, the text got a pink fringe)
            key = "#" + "".join(f"{v + (1 if v < 128 else -1):02X}" for v in (x >> 8 for x in self.root.winfo_rgb(self.cc_bar)))
            text_win.configure(bg=key)
            self.text_canvas.configure(bg=key)
            text_win.wm_attributes("-transparentcolor", key)
            self.cc_edge = style.get("captionEdge")
            text_win.attributes('-alpha', percent("captionOpacity", 100, 25))
            self.cc_box_alpha = percent("captionWindow", 0)
            self.cc_hint_font.configure(family=family, size=max(9, round(self.cc_font.cget("size") * 0.6)))
            self.cc_hint_h = self.cc_hint_font.metrics("linespace") + px(8)
            box_win.attributes('-alpha', self.cc_box_alpha)
            if opacity < 0.0:  # the default look (a custom opacity setting keeps its own)
                self.cc_alpha = percent("captionBackground", 75)
                self.root.attributes('-alpha', self.cc_alpha)
            self.cc_original = style.get("showOriginal") is True  # a small row above for the spoken line
            self.cc_live = style.get("live") is True
            self.chatbox = style.get("vrchatChatbox") is True  # sent only while the engine hears VRChat or the mic
            self.cc_height = (MAX_SCREEN_LINES * (self.cc_font.metrics("linespace") + px(5)) + px(10)  # fixed: the bottom edge never jumps
                              + (self.cc_hint_h if self.cc_original else 0))
            return self.cc_height

        def place(height, x, y):
            # the window box, the bars and the text are three windows stacked exactly on top of each other
            x, y = on_screen(x, y, window_width, height, desktop(self.root))
            for w in (box_win, self.root, text_win):
                w.geometry(f"{window_width}x{height}+{x}+{y}")
            return x, y

        def save_position(x, y):  # kept in 100%-scale pixels: the same spot after the display scale changes
            x, y = round(x / scale), round(y / scale)
            self.set_plugin_setting("x_position", x)
            self.set_plugin_setting("y_position", y)
            try:
                with open(POSITION_FILE, "w", encoding="utf-8") as f:
                    json.dump({"x": x, "y": y}, f)
            except OSError:
                pass

        def update_transcription_text():
            self.root.after(1000, update_transcription_text)  # first: an error below must not end this timer
            style = self._read_style()
            if style is not None:  # changed in the app: apply now, keeping the captions' bottom edge in place
                x, y = self.cc_home if self.cc_back is not None else (self.root.winfo_x(), self.root.winfo_y())
                old, self.cc_back = self.cc_height, None  # back to the live captions
                height = apply_style(style)
                x, y = place(height, x, y + old - height)
                if os.path.exists(POSITION_FILE):  # moved by hand: the new top edge. Else they stay at their first place
                    save_position(x, y)
                for w in (box_win, self.root, text_win):
                    no_focus(w)  # again, in case Tk rebuilt a window's style
                redraw()  # now, not at the next caption
            if self.root is not None and self.is_enabled(False):
                self.update_intermediate_label_text()

        def listen(on):  # the engine's own switch: off, it drops the sound instead of transcribing it
            import settings
            if bool(settings.GetOption("stt_enabled")) != on:
                settings.SetOption("stt_enabled", on)

        def set_paused(paused):
            # Stop in the app pauses: the captions hide and the engine stops listening but keeps its models loaded,
            # so Start shows captions again at once instead of after a minute. What was said before never shows.
            self.cc_paused = paused
            listen(not paused)
            to_live()
            with self._display_lock:
                self.transcriptions.clear()
                self.transcription_times.clear()
                self._pending.clear()
                self._sources.clear()
                self.originals.clear()
                self.current_intermediate_transcription = None
                for d in (getattr(self, "_stream_intermediates", None), getattr(self, "_stable_captions", None)):
                    if d:
                        d.clear()
                self.history = None
                self._final_cut = self._drop_seq = self._seq  # lines still being translated are dropped
            self.cc_frame = self.cc_anchor = None
            draw_lines([])
            for w in (box_win, self.root, text_win):
                show_window(w, not paused)

        def move_asked():  # a Move button in the app: the same as dragging the captions that far
            try:
                with open(MOVE_FILE, encoding="utf-8") as f:
                    dx, dy = map(int, f.read().split())
                os.remove(MOVE_FILE)
            except (OSError, ValueError):
                return  # no press, or the app is still writing it: at the next check
            to_live()  # as a click on the captions does
            self.root.update_idletasks()  # winfo_x lags until the last move is drawn
            x, y = place(self.cc_height, self.root.winfo_x() + round(dx * scale), self.root.winfo_y() + round(dy * scale))
            save_position(x, y)

        def check_queue():
            if self.close_requested.get():
                self.root.quit()
                return
            self.root.after(16, check_queue)  # 60 times a second; first: one frame that fails to draw must not freeze the captions
            frame = None
            try:
                while True:
                    frame = self.update_queue.get_nowait()  # skip stale frames, only the newest matters
            except queue.Empty:
                pass
            paused = os.path.exists(PAUSE_FILE)
            if paused != self.cc_paused:
                set_paused(paused)
            if paused:
                listen(False)  # again: the engine turns listening on as it starts
                self.cc_ticks = (self.cc_ticks + 1) % APP_CHECK_TICKS
                if not self.cc_ticks and not app_open():
                    close_console()
                return
            move_asked()
            if self.cc_back is not None and time.time() - self.cc_back_at > HISTORY_IDLE:
                to_live()
            if frame is not None and frame != self.cc_frame:  # the 1 s refresh mostly repeats the last frame
                self.cc_frame = frame
                if self.cc_back is None:  # scrolled back: shown on return
                    draw_youtube_style(*frame)

        def measure():
            caps = self.cc_small_caps
            return (lambda t: self.cc_font.measure(t.upper())) if caps else self.cc_font.measure

        def draw_youtube_style(finals, live):
            width = window_width - px(60)
            lines, self.cc_anchor = roll_up(finals, live, self.cc_anchor, MAX_SCREEN_LINES, width, measure())
            if not self.cc_live and self.cc_anchor and self.cc_anchor[0] == finals[-1] and self.cc_anchor[1]:
                # its first words scrolled off as it came in, and no draft showed them before: on rows of its own instead
                lines, self.cc_anchor = roll_up(finals[-1:], live, None, MAX_SCREEN_LINES, width, measure())
            original = self.cc_original and finals and self.originals.get(finals[-1])  # the newest finished line's
            draw_lines([Original(original)] * bool(original) + lines)

        def redraw():  # the live captions, or earlier lines while scrolled back
            if self.cc_back is not None:
                rows = self.cc_rows[self.cc_back:self.cc_back + MAX_SCREEN_LINES + self.cc_original]  # newest first
                if rows and isinstance(rows[0], Original):
                    rows.pop(0)  # its line is below, scrolled off
                while sum(not isinstance(r, Original) for r in rows) > MAX_SCREEN_LINES:
                    rows.pop()  # fits: at most MAX_SCREEN_LINES caption rows, and one small row more than that
                draw_lines(rows[::-1], HISTORY_HINT)
            elif self.cc_frame:
                draw_youtube_style(*self.cc_frame)

        def earlier_rows(n):
            """At least n wrapped rows of the lines kept when scrolling began (or all), newest first. Each line
            starts its own row; lines are wrapped only as far back as scrolled."""
            width = window_width - px(60)
            while len(self.cc_rows) < n and self.cc_used < len(self.cc_snap):
                self.cc_used += 1
                line = self.cc_snap[-self.cc_used]
                self.cc_rows += reversed(roll_up([line], "", None, len(line), width, measure())[0])
                original = self.cc_original and self.originals.get(line)
                if original:
                    self.cc_rows.append(Original(original))  # above its line
            return self.cc_rows

        def on_wheel(e):  # the wheel scrolls back through earlier lines; down past the newest: live again
            self.cc_wheel += e.delta
            steps = int(self.cc_wheel / 120)  # a notch is 120; touchpads send smaller steps
            if not steps:
                return
            self.cc_wheel -= steps * 120
            back = (self.cc_back or 0) + steps
            if back <= 0:
                to_live()
                return
            if self.cc_back is None:
                with self._display_lock:  # translator threads add lines
                    self.cc_snap = list(self.history or ())  # what was said so far: new lines show on return
                if not self.cc_snap:
                    return
                self.cc_rows, self.cc_used = [], 0
                self.cc_home = (self.root.winfo_x(), self.root.winfo_y())
                place(self.cc_height + self.cc_hint_h, self.cc_home[0], self.cc_home[1] - self.cc_hint_h)  # the hint above
            screen = MAX_SCREEN_LINES + self.cc_original
            self.cc_back = min(back, max(len(earlier_rows(back + screen)) - screen, 0))
            self.cc_back_at = time.time()
            redraw()

        def to_live():
            if self.cc_back is not None:
                self.cc_back, self.cc_snap, self.cc_rows = None, [], []
                place(self.cc_height, *self.cc_home)
                redraw()

        def draw_lines(lines, hint=None):
            # YouTube CC look: each line centered on its own bar with round corners, newest line at the bottom, all lines
            # in one window box. Box, bars and text are separate windows, each with its own opacity (Tk has one per
            # window).
            width = window_width
            height = self.cc_height + (self.cc_hint_h if hint else 0)  # winfo_height lags a resize until it is drawn
            caps = self.cc_small_caps
            for c in (self.box_canvas, self.canvas, self.text_canvas):
                c.delete("cc")
            u = max(1, round(abs(self.cc_font.cget("size")) / 10 * scale))
            r = self.cc_font.metrics("linespace") // 5  # corner radius: a fifth of a line, any size or scale
            edges = edge_copies(self.cc_edge, u)
            y, left, right, pad = height - px(4), width, 0, px(8)
            for line in reversed([Original(hint)] * bool(hint) + lines):
                small = isinstance(line, Original)  # the spoken line or the hint: one row, the hint font, as written
                font = self.cc_hint_font if small else self.cc_font
                line = fit_end(line, width - px(60), font.measure) if small else line.upper() if caps else line
                pieces, xs, anchor = visual_order(line), [width // 2], "s"
                if len(pieces) > 1:  # right to left: each word placed on its own, centered together
                    gap, xs, anchor = font.measure(" "), [], "sw"
                    x = width // 2 - (sum(map(font.measure, pieces)) + gap * (len(pieces) - 1)) // 2
                    for piece in pieces:
                        xs.append(x)
                        x += font.measure(piece) + gap
                ids = []
                for x, piece in zip(xs, pieces):
                    for dx, dy, c in () if small else edges:
                        self.text_canvas.create_text(x + dx, y + dy, text=piece, fill=c, font=font,
                                                     anchor=anchor, tags="cc")
                    ids.append(self.text_canvas.create_text(x, y, text=piece, fill=self.cc_color, font=font,
                                                            anchor=anchor, tags="cc"))
                x1, y1, x2, y2 = self.text_canvas.bbox(*ids)
                if self.cc_alpha > 0:
                    rounded_box(self.canvas, x1 - pad, y1, x2 + pad, y2, r, fill=self.cc_bar, outline="", tags="cc")
                left, right, y = min(left, x1), max(right, x2), y1  # bars touch, like YouTube's stacked line boxes
            if lines and self.cc_box_alpha > 0:
                rounded_box(self.box_canvas, left - pad - 2 * u, y - 2 * u, right + pad + 2 * u, height, r + 2 * u,
                            fill=self.cc_box, outline="", tags="cc")

        scale = 1.0
        try:  # sharp captions on a scaled display (125%, 150%, 200%): Windows otherwise draws them small and stretches
            # them, blurry. Only this thread's windows; sizes below are given at 100% and scaled here.
            import ctypes
            user32 = ctypes.WinDLL("user32")
            user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            if user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-2)):  # DPI_AWARENESS_CONTEXT_SYSTEM_AWARE
                scale = user32.GetDpiForSystem() / 96 or 1.0
        except (AttributeError, OSError):
            pass  # not Windows, or older than Windows 10 1607: as before
        self.cc_scale = scale

        def px(n):
            return round(n * scale)

        top_position = px(int(self.get_plugin_setting("top")))
        bottom_position = px(int(self.get_plugin_setting("bottom")))

        window_width = px(int(self.get_plugin_setting("window_width")))
        window_height = px(int(self.get_plugin_setting("window_height")))

        transparency_color = self.get_plugin_setting("transparency_color")
        opacity = float(self.get_plugin_setting("opacity"))

        font_size = int(self.get_plugin_setting("font_size"))
        font_color = self.get_plugin_setting("font_color")
        font_background_color = self.get_plugin_setting("font_background_color")
        if font_background_color == "transparent":
            font_background_color = transparency_color

        self.root = tk.Tk()
        self.root.report_callback_exception = lambda kind, e, tb: print_error(e)  # Tk's own printer quotes the message
        self.close_requested = tk.BooleanVar(self.root, False)

        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        # -1: never moved. In the middle, at the top or the bottom (below, once the height is known), on any screen
        x_pos, y_pos = (int(self.get_plugin_setting(f"{axis}_position", -1)) for axis in "xy")
        x_pos = (screen_width - window_width) // 2 if x_pos == -1 else px(x_pos)
        y_pos = None if y_pos == -1 else px(y_pos)
        try:
            with open(POSITION_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            x_pos, y_pos = px(int(saved["x"])), px(int(saved["y"]))
        except (OSError, ValueError, TypeError, KeyError):
            pass  # none yet: the profile's

        self.root.geometry(f"{window_width}x{window_height}+{x_pos}+{y_pos or 0}")
        self.root.configure(bg=transparency_color)
        self.root.overrideredirect(True)
        self.root.attributes('-alpha', opacity)
        self.root.attributes('-topmost', True)
        self.root.lift()
        if opacity < 0.0:
            self.root.attributes('-alpha', 0.8)
            self.root.wm_attributes("-transparentcolor", transparency_color)

        families = set(tkfont.families(self.root))
        self.cc_font = tkfont.Font(self.root, family="Arial", size=font_size, weight="normal")
        tk.Label(self.root, font=self.cc_font)  # never shown: Tk loads a font again for each measure if nothing uses it
        self.cc_hint_font = tkfont.Font(self.root, family="Arial", size=12, weight="normal")
        self.cc_back = None  # wrapped rows scrolled back from the newest; None: the live captions
        self.cc_back_at, self.cc_wheel, self.cc_home = 0, 0, (0, 0)
        self.cc_snap, self.cc_rows, self.cc_used = [], [], 0
        default_bar = "#080808" if font_background_color in ("black", transparency_color) else font_background_color
        self.cc_anchor = None
        self.cc_frame = None
        self.cc_alpha = 1.0
        self.cc_original = False
        self.style_mtime = None

        self.canvas = tk.Canvas(self.root, bg=transparency_color, highlightthickness=0)  # the bars
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.label = None

        def overlay():  # a see-through window over the video: only what is drawn on its canvas shows
            w = tk.Toplevel(self.root, bg=transparency_color)
            w.overrideredirect(True)
            w.attributes('-topmost', True)
            w.wm_attributes("-transparentcolor", transparency_color)
            c = tk.Canvas(w, bg=transparency_color, highlightthickness=0)
            c.pack(fill=tk.BOTH, expand=True)
            return w, c

        box_win, self.box_canvas = overlay()  # YouTube's caption "window", one box behind all lines
        text_win, self.text_canvas = overlay()  # the text on top, with its own opacity
        self.root.lift()
        text_win.lift()

        def on_press(e):  # the captions move by dragging them: their text, bars or box (the rest is see-through)
            self.root.lift()  # and clicking a lower window must not cover the ones above it
            text_win.lift()
            if self.cc_back is not None:  # scrolled back: a click returns to the live captions
                to_live()
                return
            self.drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y(), None)

        def on_motion(e):
            if self.drag:
                x, y = e.x_root - self.drag[0], e.y_root - self.drag[1]
                for w in (box_win, self.root, text_win):
                    w.geometry(f"+{x}+{y}")
                self.drag = (*self.drag[:2], (x, y))  # winfo_x lags until the move is drawn

        def on_release(e):
            if self.drag and self.drag[2]:
                save_position(*self.drag[2])
            self.drag = None

        self.drag = None
        for c in (self.box_canvas, self.canvas, self.text_canvas):
            c.configure(cursor="fleur")
            c.bind("<Button-1>", on_press)
            c.bind("<B1-Motion>", on_motion)
            c.bind("<ButtonRelease-1>", on_release)
            c.bind("<MouseWheel>", on_wheel)
        window_height = apply_style(self._read_style() or {})  # YouTube's defaults: white text on #080808 at 75%
        if y_pos is None:
            y_pos = top_position or screen_height - window_height - bottom_position
        place(window_height, x_pos, y_pos)
        for w in (box_win, self.root, text_win):
            no_focus(w)
        self.cc_paused, self.cc_ticks = False, 0
        try:
            os.remove(MOVE_FILE)  # a press the last run never saw must not move these captions
        except OSError:
            pass
        if os.path.exists(PAUSE_FILE):  # loaded ahead by the app, paused until Start
            set_paused(True)

        self.root.after(100, check_queue)
        self.root.after(1000, update_transcription_text)
        self.root.mainloop()

    def stop(self):
        if self.root is not None:
            self.close_requested.set(True)
            if self.tkinter_thread is not None:
                self.tkinter_thread.join()
                self.tkinter_thread = None
            self.root = None
            self.label = None
            self.update_queue = None
            self.history = None

    def init(self):

        # prepare all possible settings
        self.init_plugin_settings(
            {
                # General
                "transcription_keep_last": True,
                "transcription_limit": {"type": "slider", "min": 1, "max": 10, "step": 1, "value": 3},
                "transcription_display_time": {"type": "slider", "min": 0, "max": 90, "step": 1, "value": 15},
                "transcription_display_source_transcript": False,
                "reverse_order_transcriptions": True,
                "extra_intermediate_line": True,
                "streaming_max_characters": {"type": "slider", "min": 100, "max": 2000, "step": 50, "value": 500},
                # With txt_translate off in the profile, the plugin translates (see PluginTranslator).
                "plugin_translation": True,
                "plugin_translation_fast_device": {"type": "select", "value": "cuda", "values": ["cuda", "cpu"]},
                # milmmt = 1B (2.3 GB), milmmt_int8 = same model in 0.9 GB, milmmt4b = 4B int8 (3.8 GB, better, ~2.6x
                # slower), nllb = fastest and lightest, rougher, lfm2_vulkan = LFM2 on an AMD or Intel GPU for
                # Japanese<->English and NLLB for the rest (see LlamaRunner).
                "plugin_translation_fast_model": {"type": "select", "value": "milmmt", "values": ["milmmt", "milmmt_int8", "milmmt4b", "nllb", "lfm2_vulkan"]},
                # A second model re-translates finals and swaps them in: lfm2 = LFM2-350M-ENJP-MT (0.7 GB, light
                # profile), milmmt4b = MiLMMT-4B int8 (3.8 GB, ~0.6 s, clearly better than the 1B).
                "plugin_translation_upgrade": False,
                "plugin_translation_upgrade_model": {"type": "select", "value": "lfm2", "values": ["lfm2", "milmmt4b"]},
                # Whisper large-v3-turbo on an AMD or Intel GPU (see WhisperRunner); off unless a profile turns it on
                "whisper_vulkan": False,

                # Position
                "top": 30,
                "bottom": 0,
                "window_width": 800,
                "window_height": 400,
                "x_position": -1,
                "y_position": -1,

                # Styling
                "font_size": 20,
                "font_color": "white",
                "transparency_color": "black",
                "font_background_color": "transparent",
                "opacity": {"type": "slider", "min": -0.01, "max": 1.0, "step": 0.01, "value": -0.01},
            },
            settings_groups={
                "General": ["transcription_keep_last", "transcription_limit", "transcription_display_time", "transcription_display_source_transcript", "reverse_order_transcriptions", "extra_intermediate_line", "streaming_max_characters", "plugin_translation", "plugin_translation_fast_device", "plugin_translation_fast_model", "plugin_translation_upgrade", "plugin_translation_upgrade_model", "whisper_vulkan"],
                "Position": ["top", "bottom", "window_width", "window_height", "x_position", "y_position"],
                "Styling": ["font_size", "font_color", "transparency_color", "font_background_color", "opacity"],
            }
        )

        self.transcription_keep_last = self.get_plugin_setting("transcription_keep_last")
        self.transcription_limit = int(self.get_plugin_setting("transcription_limit"))
        self.transcription_display_time = int(self.get_plugin_setting("transcription_display_time"))
        self.transcriptions = deque(maxlen=self.transcription_limit)
        self.transcription_times = {}
        self._pending = {}  # seq of a final still being translated -> the live-line text shown for it meanwhile
        self._sources = {}  # seq of a final still being translated -> what was said
        self.originals = {}  # shown line -> what was said, for Show original (memory only, like the history)
        if self._display_lock is None:
            self._display_lock = threading.RLock()

        if self.translator is None and self.is_enabled(False) and self.get_plugin_setting("plugin_translation"):
            import settings
            # same language spoken and wanted: show what is said, no translation model
            if not settings.GetOption("txt_translate") and settings.GetOption("src_lang") != settings.GetOption("trg_lang"):
                self.translator = PluginTranslator(self._show_live, self._show_final, self._show_final,
                                                   self.get_plugin_setting("plugin_translation_fast_device"),
                                                   bool(self.get_plugin_setting("plugin_translation_upgrade")),
                                                   self.get_plugin_setting("plugin_translation_fast_model"),
                                                   self.get_plugin_setting("plugin_translation_upgrade_model"))

        if self.is_enabled(False) and not EARLY_FINAL_STARTED:
            EARLY_FINAL_STARTED.append(True)
            if self.get_plugin_setting("whisper_vulkan"):
                vulkan_whisper()
            threading.Thread(target=early_final, daemon=True).start()
            threading.Thread(target=short_window, daemon=True).start()

        if self.root is None and self.is_enabled(False):
            self.update_queue = queue.Queue()
            self.tkinter_thread = threading.Thread(target=self.tkinter_thread_func, daemon=True)
            self.tkinter_thread.start()
        else:
            self.stop()

    # Add a new method for intermediate text handling
    def update_intermediate_label_text(self):
        # Translator threads swap lines in place; don't expire lines halfway through a swap.
        with self._display_lock:
            self._update_intermediate_label_text()

    def _update_intermediate_label_text(self):
        # Remove expired transcriptions from the queue and the timestamp dict
        current_time = time.time()
        self.transcription_keep_last = self.get_plugin_setting("transcription_keep_last")
        self.transcription_display_time = int(self.get_plugin_setting("transcription_display_time"))

        if not self.transcription_keep_last or len(self.transcriptions) > 1:
            # Timestamps are keyed by text, so a line shown twice has one timestamp; once the first copy
            # expires the second has none and counts as expired too (it used to stay up until pushed out).
            while self.transcriptions and (current_time - self.transcription_times.get(self.transcriptions[0], 0)) > self.transcription_display_time:
                self.transcription_times.pop(self.transcriptions.popleft(), None)
        # Lines pushed out by the deque's maxlen leave their timestamps behind; drop those.
        if len(self.transcription_times) > len(self.transcriptions):
            shown = set(self.transcriptions)
            for text in [t for t in self.transcription_times if t not in shown]:
                del self.transcription_times[text]

        # A live line whose final never came. At least 15 s: on a slow processor the final itself takes a while.
        if self._live_at and current_time - self._live_at > max(self.transcription_display_time, 15):
            self.current_intermediate_transcription = self._live_at = None
            self.__dict__.pop("_drafts", None)  # or the next sentence, starting with the same words, stays hidden

        # Finished lines + the still-changing live text; the overlay rolls them up like YouTube live captions.
        live = [self.current_intermediate_transcription if self.cc_live else ""]
        live.extend(getattr(self, "_stream_intermediates", {}).values())
        live.extend(getattr(self, "_stable_captions", {}).values())
        if self.update_queue is None:  # the overlay was closed; a translator thread may still finish a line
            return
        self.update_queue.put((list(self.transcriptions), " ".join(t for t in live if t)))

    def _select_display_text(self, pipeline_text, result_obj):
        original_text = str(result_obj.get("text") or "")
        translated_text = str(result_obj.get("txt_translation") or "").strip()
        source_id = str(result_obj.get("audio_source_id") or "main")

        # Additional audio routes explicitly choose whether their result goes
        # through text translation. Honor the text passed through that route's
        # output pipeline. The legacy plugin preference continues to control
        # the main microphone so existing profiles keep their old behavior.
        if source_id != "main":
            route_text = str(pipeline_text or "").strip()
            return route_text or translated_text or original_text

        if not self.get_plugin_setting("transcription_display_source_transcript") and translated_text:
            return translated_text
        return original_text

    def streaming_caption_text(self, text, result_obj):
        return self._select_display_text(text, result_obj)

    def stt_caption(self, text, result_obj):
        if not self.is_enabled(False):
            return
        if not hasattr(self, "_stable_captions"):
            self._stable_captions = {}
        source = str(result_obj.get("audio_source_id") or "main")
        getattr(self, "_stream_intermediates", {}).pop(source, None)
        if result_obj.get("display_done"):
            self._stable_captions.pop(source, None)
        else:
            self._stable_captions[source] = text
        self.update_intermediate_label_text()

    def _trace(self, ev, **kw):
        """Benchmark hook (replaced by the bench harness); does nothing normally."""

    def _plugin_translates(self, result_obj):
        return (self.translator is not None and not result_obj.get("txt_translation")
                and not result_obj.get("streaming")
                and str(result_obj.get("audio_source_id") or "main") == "main"
                and not self.get_plugin_setting("transcription_display_source_transcript"))

    def _source_language(self, result_obj):
        """The language this line is translated from: the profile's, or with spoken "Auto" the one Whisper heard
        in it (a language the app doesn't list: the last one heard). It travels with the line through the queues.
        Whisper often calls Japanese TV sound Korean and still writes it in Japanese, so kana or Hangul decide when the
        line has no letter of the language it named (Chinese: when they outnumber its characters). So a line of another
        language that quotes a Japanese or Korean word stays."""
        import settings
        if str(settings.GetOption("current_language") or "").casefold() not in ("auto", "", "none", "null"):
            return settings.GetOption("src_lang")
        spoken = WHISPER_TO_NLLB.get(str(result_obj.get("language") or ""))
        text = str(result_obj.get("text") or "")
        kana, hangul = len(re.findall("[ぁ-ゖァ-ヺ]", text)), len(re.findall("[가-힣]", text))
        if spoken in ("jpn_Jpan", "kor_Hang"):
            wrong = not (kana if spoken == "jpn_Jpan" else hangul)
        elif spoken in ("zho_Hans", "yue_Hant"):
            wrong = kana + hangul > len(re.findall("[㐀-鿿]", text))
        else:
            wrong = not re.search(r"[^\W\d_ぁ-ヿ㐀-鿿가-힣々]", text)  # no letter but Japanese, Chinese or Korean ones
        if wrong and (kana or hangul):
            spoken = "jpn_Jpan" if kana > hangul else "kor_Hang"
        if spoken:
            self.translator.spoken = spoken
        return spoken or self.translator._languages()[0]

    def _submit_translation(self, text, is_final, src, said=None):
        with self._display_lock:
            self._seq += 1
            seq = self._seq
            if is_final:
                # The live line already shows this sentence (translated from a draft): keep it on screen as a
                # finished line until the final's translation replaces it, instead of the next sentence's first
                # words wiping it out for the ~0.2-2 s the translation takes.
                # Not while an earlier line is still to come: that one would show below it.
                live = self.current_intermediate_transcription
                if (self.cc_live and live and self._live_seq > self._final_cut and live not in self.transcriptions
                        and not self._line_to_come()):
                    self._pending[seq] = live
                    self.current_intermediate_transcription = None
                    self._append_final(live)
                    self._keep_original(live, text)
                self._sources[seq] = said or text
                self._final_cut = seq
        self.translator.submit(seq, text, is_final, src)
        if is_final:
            self.update_intermediate_label_text()

    def _line_to_come(self):
        """An earlier finished line is still being translated and nothing stands in for it on the screen."""
        return any(seq not in self._pending for seq in self._sources)

    def _drop_live(self):
        """A final with nothing to show: its drafts go. An earlier sentence's draft stays until its translation shows."""
        with self._display_lock:
            if self._live_seq > self._final_cut:
                self.current_intermediate_transcription = None
            self._final_cut = self._seq
        self.update_intermediate_label_text()

    def _show_live(self, seq, text):
        text = collapse_repeats(text)
        with self._display_lock:
            if seq <= self._final_cut or seq <= self._live_seq:
                return  # a final or a newer draft already took over the live line
            self._live_seq, self._live_at = seq, time.time()
            self.current_intermediate_transcription = text
            self._trace("live_shown", text=text)
        self.update_intermediate_label_text()

    def _add_line(self, text):  # a finished line: shown, and kept for scrolling back
        self.transcriptions.append(text)
        self.transcription_times[text] = time.time()
        if self.history is None:
            self.history = deque(maxlen=HISTORY_LINES)
        self.history.append(text)

    def _replace_in_history(self, old, text):  # text None: takes `old` out
        h = self.history or ()
        for i in range(len(h) - 1, max(len(h) - 50, 0) - 1, -1):  # it is one of the newest
            if h[i] == old:
                if text is None:
                    del h[i]
                else:
                    h[i] = text
                return

    def _append_final(self, text):
        """Shows a finished line; False if it is empty or the one just shown (a looping segment)."""
        if text and not (self.transcriptions and self.transcriptions[-1] == text):
            self._add_line(text)
            self._trace("final_shown", text=text)
            return True
        return False

    def _replace_final(self, old, text):
        """Swaps the shown line `old` for `text` in place, keeping its expiry. False if `text` is the line just
        above it (a looping segment, as in _append_final): `old` goes and nothing new shows."""
        if old != text:
            i = len(self.transcriptions) - 1 - list(reversed(self.transcriptions)).index(old)
            shown = self.transcription_times.pop(old, time.time())
            if i and self.transcriptions[i - 1] == text:
                del self.transcriptions[i]
                self._replace_in_history(old, None)
                return False
            self.transcriptions[i] = text
            self._replace_in_history(old, text)
            self.transcription_times[text] = shown
            self._trace("final_upgraded", old=old, text=text, after_ms=round(1000 * (time.time() - shown)))
        return True

    def _keep_original(self, text, original):
        if original and original != text:
            self.originals[text] = original
            while len(self.originals) > HISTORY_LINES:
                del self.originals[next(iter(self.originals))]  # the oldest

    def _show_final(self, seq, text):
        text = collapse_repeats(text)
        with self._display_lock:
            original = self._sources.pop(seq, None)
            if seq <= self._drop_seq:
                return
            if self._live_seq <= seq:
                self.current_intermediate_transcription = None  # the live line was this sentence
            old = self._pending.pop(seq, None)
            new = self._replace_final(old, text) if old in self.transcriptions else self._append_final(text)
            self._keep_original(text, original)
        self.update_intermediate_label_text()
        if new:
            self._chat(text, seq)

    glossary_file, glossary_mtime, glossary = GLOSSARY_FILE, None, None  # see your_words
    chatbox = False  # the app's VRChat chatbox switch
    _chat_seq = 0  # the newest line sent to the chatbox

    def _chat(self, text, seq=None):
        """Sends a finished line to VRChat's chatbox on this PC: the engine's own OSC sender, which splits it into
        the chatbox's 144 characters and keeps messages 1.5 s apart. Send-only, nothing listens."""
        if not self.chatbox or not text or text in _TAGS:  # a sound ([music] in the world) isn't something said
            return
        if getattr(self, "cc_paused", False):  # a line finished after Stop, from sound heard before it: not shown
            return
        if seq is not None:
            if seq < self._chat_seq:  # a line that finished after a newer one is skipped, not reordered
                return  # (the chatbox shows one message: an older one last would hide the newest)
            self._chat_seq = seq
        try:
            import settings
            # what the engine listens to, not the window's choice: Listen to only changes at the next Start
            process = str(settings.GetOption("audio_input_process") or "").lower()
            device = str(settings.GetOption("audio_input_device") or "")
            if process != "vrchat.exe" and not (not process and device and not device.endswith("[Loopback]")):
                return
            import VRC_OSCLib
            gap = float(settings.GetOption("osc_min_time_between_messages") or 1.5)
            VRC_OSCLib.set_min_time_between_messages(gap)
            VRC_OSCLib.Chat_chunks(text, chunk_size=int(settings.GetOption("osc_chat_limit") or 144), delay=gap,
                                   initial_delay=gap, address=settings.GetOption("osc_address") or "/chatbox/input",
                                   ip="127.0.0.1", port=int(settings.GetOption("osc_port") or 9000))  # never another PC
        except Exception as e:  # a bad setting: the captions go on (only the error's kind: the log never gets words)
            print("VRChat chatbox failed:", type(e).__name__)

    def update_label(self, pipeline_text, result_obj, is_final=False):
        raw_source = str(result_obj.get("text") or "")[-MAX_TEXT:]
        source_text = strip_outro(raw_source)
        tag = sound_tag(source_text)
        if (raw_source.strip() and not source_text.strip()) or (
                tag is None and (is_filler(source_text) or is_char_loop(source_text) or is_fake(source_text))):
            if is_final and self._display_lock is not None:
                self._drop_live()  # nothing worth showing
            return
        if tag is None and self._plugin_translates(result_obj):
            import settings
            src = self._source_language(dict(result_obj, text=source_text))  # without a made-up Japanese outro
            if src != settings.GetOption("trg_lang"):  # else already in the captions' language: shown as said
                self._submit_translation(source_text, is_final, src)
                return
        seq = None
        if self._display_lock is not None and not result_obj.get("streaming"):
            with self._display_lock:  # numbered like the translated lines, so an older one can't take its place
                self._seq += 1
                seq = self._seq
                if is_final:
                    self._final_cut = seq  # drafts still being translated are outdated now
        source_text = your_words(self, source_text)
        # the line as said, without the made-up outro (when nothing is translated, it's what is shown); another audio
        # route shows the text it passes on, capped the same way
        shown = self._select_display_text(pipeline_text, dict(result_obj, text=source_text))[-MAX_TEXT:]
        translated_text = tag or collapse_repeats(shown)
        if is_final and seq and self.translator is not None and self.translator.ready:  # still loading: show it now
            with self._display_lock:
                wait = self._line_to_come()
            if wait:
                self._submit_translation(translated_text, True, AS_SAID, source_text)  # shows after that line
                return
        if is_final and self.transcriptions and self.transcriptions[-1] == translated_text:
            # Same line again (e.g. a looping segment): just clear the live line, don't stack a duplicate.
            self.current_intermediate_transcription = None
            self.update_intermediate_label_text()
            return

        if result_obj.get("streaming") and result_obj.get("display_mode") == "blocks":
            return
        if result_obj.get("streaming"):
            from streaming_text import StreamRevisionTracker, rolling_text
            if not hasattr(self, "_stream_revisions"):
                self._stream_revisions = StreamRevisionTracker()
                self._stream_intermediates = {}
            if not self._stream_revisions.accept(result_obj):
                return
            source_id = str(result_obj.get("audio_source_id") or "main")
            getattr(self, "_stable_captions", {}).pop(source_id, None)
            translated_text = rolling_text(translated_text, self.get_plugin_setting("streaming_max_characters", 500))
            if is_final:
                self._stream_intermediates.pop(source_id, None)
                if translated_text:
                    self._add_line(translated_text)
                    self._chat(translated_text)
            else:
                self._stream_intermediates[source_id] = translated_text
            self.update_intermediate_label_text()
            return

        # If this is a final transcription, add to transcriptions and reset intermediate text
        if is_final or (not is_final and not self.get_plugin_setting("extra_intermediate_line")):
            with self._display_lock:  # a translator thread may be swapping a line in place
                self._add_line(translated_text)
                self._keep_original(translated_text, source_text)
                self.current_intermediate_transcription = None
                self._trace("final_shown", text=translated_text)
            if is_final:
                self._chat(translated_text, seq)
        else:
            # Otherwise, update the intermediate text
            if translated_text != self.current_intermediate_transcription:
                self._trace("live_shown", text=translated_text)
            with self._display_lock:
                self._live_seq = seq
                self.current_intermediate_transcription = translated_text

        self.update_intermediate_label_text()

    def stt(self, text, result_obj):
        source = str(result_obj.get("audio_source_id") or "main")
        getattr(self, "_drafts", {}).pop(source, None)
        if not self.is_enabled(False):
            return
        if text.strip() != "" or result_obj.get("streaming"):
            self.update_label(text, result_obj, is_final=True)
        elif source == "main" and self._display_lock is not None:  # the final pass heard nothing: the drafts go
            self._drop_live()

    @staticmethod
    def _whisper_on_gpu():
        try:
            import settings
        except ImportError:
            return True
        return str(settings.GetOption("ai_device") or "").casefold() != "cpu"

    def stt_intermediate(self, text, result_obj):
        if self.is_enabled(False) and text.strip() != "":
            self._live_at = time.time()
            if not result_obj.get("streaming") and text.strip() == str(result_obj.get("text") or "").strip():
                # Whisper rewrites a sentence's newest words as it hears more, so a lone draft is often wrong. The
                # live line shows the newest draft less its last word (CJK: 3 characters), or what two drafts in a
                # row agree on if that's longer, so it needn't wait for the next draft (~0.5 s on GPU, ~2 s on CPU).
                # Bench: English 96% -> 97.5% accurate on GPU, 98% on CPU; Japanese 83% -> 86% on GPU, all +0-0.4 s.
                # Japanese on CPU waits for two drafts to agree: 73% -> 77-80%, +2 s (one draft: 73.5%).
                drafts = self.__dict__.setdefault("_drafts", {})
                source = str(result_obj.get("audio_source_id") or "main")
                prev, shown = drafts.get(source, ("", ""))
                agreed = agreed_start(prev, text)
                cjk = ord(text.rstrip()[-1]) >= 0x2E80
                if not cjk or self._whisper_on_gpu():
                    agreed = max(agreed, agreed_start(text, text, 3 if cjk else 1), key=len)
                if not self.cc_live:  # hidden: only there for the finished line, which reuses a draft with its exact text
                    agreed = str(result_obj.get("text") or "")
                drafts[source] = (text, agreed or shown)
                if not agreed or agreed == shown:
                    return
                text, result_obj = agreed, dict(result_obj, text=agreed)
            self.update_label(text, result_obj, is_final=False)

    def on_enable(self):
        self.init()

    def on_disable(self):
        self.stop()
