# Offline check: a final equal to a recent or in-flight draft reuses that draft's translation (no second model run),
# and a queued line keeps the language it was spoken in when spoken "Auto" switches.
# usage: python bench/test_translator.py
import contextlib, gc, hashlib, importlib.util, io, json, mmap, os, re, struct, sys, tempfile, threading, time, types

sys.modules["Plugins"] = types.SimpleNamespace(Base=object)
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Plugins", "subtitle_display_plugin.py")
spec = importlib.util.spec_from_file_location("sdp", path)
sdp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sdp)

# NLLB drops sentences when a line has several: each goes in as its own, in one batch, and comes back in order. No cut in a
# quote, before what says it was one (と言いました), after a title, "U.S." or the 3. of a date, before a small letter,
# nor one that leaves a few letters alone (NLLB makes things up for those)
for line in ("今日は天気がいいですね。|散歩に行きませんか？|公園で待っています！", "とても楽しかった!|また行きたいです", "すごいですね!?|また行きたいです",
             "もう帰りましょう。|　明日も早いです。", "はい。今日は天気がいいですね。", "今日は天気がいいですね。はい。", "楽しかったです（本当に。）また行きたいです。",
             "彼は「もう帰ろう。早くしよう。」と言いました。|私も帰りました。", "彼は『もう帰ろう。早くしよう。』と言いました。", "そうですか", "",
             "どうしたん?って言って、笑いました。", "頑張りましょう！と言いました。", "とても楽しかった!|ところで明日は何をしますか？",
             "他说：“我们现在走吧。”然后他就离开了。", '친구가 "어디 가세요?"라고 물었어요.',
             "We work for the U.S. Army in Japan.| It is a good place.", "We thank Dr. Smith for this.", "It costs 3.50 now.",
             "Das Treffen ist am 3. Oktober in Berlin.", "They won the match 3-1.| First we eat lunch.",
             "Die Dra. López war auf dem Mt. Fuji, Nr. 5 und No. 1 hier.", "I think... we should go home now.",
             "We met Capt. Smith, Sgt. Jones, Lt. Brown, Col. Grey, Gov. Hall and Rev. Martin Dale.",
             "Vi ses kl. 8 vid bron, sade hon.", "Het is nr. 5 van ca. 30 huizen hier.",
             "Tôi rất thích nghe dân ca.| Bạn có thích không?",         # "ca", "Gen" also end a sentence
             "Das liegt an einem einzigen Gen.| Es wird vererbt.",
             "That was fun!| Shall we go again?| I would like that…| Really."):  # | is where it is cut
    got = "|".join(sdp.sentences(line.replace("|", "")))
    assert got == re.sub(r"\|\s", "|", line), f"sentences: {got}, not {line}"
batches = []


class Words:  # NLLB's tokenizer, one token per text
    encode = staticmethod(lambda text: [text])
    convert_ids_to_tokens = convert_tokens_to_ids = staticmethod(list)
    decode = staticmethod(lambda ids, skip_special_tokens: "".join(ids) + " ")


class Batch:  # NLLB in CTranslate2: the target language token, then the translation
    def translate_batch(self, lines, target_prefix, **kw):
        batches.append(lines)
        return [types.SimpleNamespace(hypotheses=[[trg, f"[{line[0]}]"]]) for line, (trg,) in zip(lines, target_prefix)]


p = sdp.PluginTranslator.__new__(sdp.PluginTranslator)
p.milmmt = p.gpu = None
p.fast = Words(), Batch()
p._languages = lambda: ("jpn_Jpan", "eng_Latn")
got = p._fast_translate("今日は天気がいいですね。散歩に行きませんか？", "jpn_Jpan")
assert got == "[今日は天気がいいですね。] [散歩に行きませんか？]", f"a line of two sentences became {got}"
assert len(batches) == 1, f"two sentences took {len(batches)} runs"

# LFM2's download: a file that doesn't match its pinned SHA-256 stops the load and is set aside, so the next start
# downloads it again. The real loader runs, with stand-ins for torch, transformers and the downloader.
assert len(sdp.LFM2_SHA256) == 7 and all(re.fullmatch("[0-9a-f]{64}", s) for s in sdp.LFM2_SHA256.values()), \
    "a pinned LFM2 hash is malformed"
served = {"config.json": b"{}", "model.safetensors": b"changed"}
pinned = {name: hashlib.sha256(data).hexdigest() for name, data in (("config.json", b"{}"), ("model.safetensors", b"weights"))}
fetched = []


def snapshot_download(repo, revision, local_dir, allow_patterns):
    fetched.append((revision, tuple(allow_patterns)))
    for name, data in served.items():
        if not os.path.exists(os.path.join(local_dir, name)):  # as with local_dir: a file already there stays
            with open(os.path.join(local_dir, name), "wb") as f:
                f.write(data)


def from_pretrained(folder, **kw):
    return types.SimpleNamespace(eos_token_id=0, convert_tokens_to_ids=lambda t: 1,
                                 to=lambda device: types.SimpleNamespace(eval=lambda: "model"))


fakes = {"torch": types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False), bfloat16=None, float32=None),
         "transformers": types.SimpleNamespace(AutoTokenizer=types.SimpleNamespace(from_pretrained=from_pretrained),
                                               AutoModelForCausalLM=types.SimpleNamespace(from_pretrained=from_pretrained)),
         "huggingface_hub": types.SimpleNamespace(snapshot_download=snapshot_download)}
saved = {k: sys.modules.get(k) for k in fakes}, sdp.LFM2_SHA256, sdp.LFM2_DIR, sys.stdout, sys.stderr
log = io.StringIO()
p = sdp.PluginTranslator.__new__(sdp.PluginTranslator)
p.fast_device = "cpu"


def put(folder, name, data):
    with open(os.path.join(folder, name), "wb") as f:
        f.write(data)


def get(folder, name):  # None for a missing file: a broken loader then fails an assertion below, not here
    try:
        with open(os.path.join(folder, name), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


try:
    sys.modules.update(fakes)
    sys.stdout = sys.stderr = log
    sdp.LFM2_SHA256 = pinned
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as c, tempfile.TemporaryDirectory() as d:
        sdp.LFM2_DIR = a
        first = p._load_lfm2()  # the server sends changed weights
        files_a = sorted(os.listdir(a))
        served["model.safetensors"] = b"weights"
        second, fetches = p._load_lfm2(), len(fetched)  # the next start downloads them again
        mark_a = get(a, "checked.txt")
        sdp.LFM2_DIR = c  # a download that stopped after the weights, before config.json
        put(c, "model.safetensors", b"weights")
        third = p._load_lfm2()
        files_c = sorted(os.listdir(c))
        sdp.LFM2_DIR = d  # files an older commit (or an older app, or a check that stopped) left: all there, one changed
        put(d, "config.json", b"{}")
        put(d, "model.safetensors", b"older")
        put(d, "checked.txt", b"an older commit")
        fourth = p._load_lfm2()
        model_d, mark_d = get(d, "model.safetensors"), get(d, "checked.txt")
finally:
    for k, v in saved[0].items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v
    sdp.LFM2_SHA256, sdp.LFM2_DIR, sys.stdout, sys.stderr = saved[1:]
said = log.getvalue()
assert first is None, "a changed download loaded\n" + said
assert files_a == ["config.json", "model.safetensors.bad"], f"a changed file was not set aside: {files_a}\n" + said
assert second is not None and fetches == 2, f"a set-aside file was not downloaded again: {fetches}\n" + said
assert mark_a == sdp.LFM2_REVISION.encode(), f"a clean check was not recorded: {mark_a}\n" + said
assert third is not None and files_c == ["checked.txt", "config.json", "model.safetensors"], \
    f"a stopped download was not finished: {files_c}\n" + said
assert fourth is not None and model_d == b"weights" and mark_d == mark_a, \
    f"a file that was never checked stayed: {model_d} {mark_d}\n" + said
assert set(fetched) == {(sdp.LFM2_REVISION, tuple(pinned))}, f"LFM2 was fetched at another commit or with more files: {fetched}"


# MiLMMT 4B's RoPE scaling (linear, factor 8 on its full-attention layers), which the engine's CTranslate2 leaves out
# of its conversion: added to model.bin before the model loads, also to a copy converted before, and only once. A small
# model.bin in ctranslate2's layout; the real loader runs, with stand-ins for ctranslate2 and transformers.
def ct2_name(s):
    return struct.pack("<H", len(s) + 1) + s.encode() + b"\0"


def ct2_bin(variables, aliases, version=6):  # ctranslate2's specs/model_spec.py _serialize, binary version 6
    out = struct.pack("<I", version) + ct2_name("TransformerDecoderSpec") + struct.pack("<II", 8, len(variables))
    for name, (shape, dtype, data) in variables.items():
        out += ct2_name(name) + struct.pack(f"<B{len(shape)}IBI", len(shape), *shape, dtype, len(data)) + data
    out += struct.pack("<I", len(aliases))
    for alias, name in aliases.items():
        out += ct2_name(alias) + ct2_name(name)
    return out


def ct2_read(folder):  # (variables, aliases) as ct2_bin takes them; None for a missing or broken model.bin
    f = io.BytesIO(get(folder, "model.bin") or b"")

    def num(fmt):
        return struct.unpack("<" + fmt, f.read(struct.calcsize("<" + fmt)))

    def name():
        raw = f.read(num("H")[0])
        return raw[:-1].decode() if raw.endswith(b"\0") else None

    try:
        num("I"), name(), num("I")
        variables, aliases = {}, {}
        for _ in range(num("I")[0]):
            key = name()
            shape = num(f"{num('B')[0]}I")
            dtype, size = num("BI")
            variables[key] = (shape, dtype, f.read(size))
        for _ in range(num("I")[0]):
            alias = name()
            aliases[alias] = name()
        return (variables, aliases) if not f.read() else None
    except (struct.error, ValueError):  # ran out of bytes, or a name isn't text
        return None


def try_patch(ct2_dir, hf_dir):  # an error is returned, so a broken check fails an assertion below
    try:
        return sdp.add_rope_scaling(ct2_dir, hf_dir)
    except Exception as e:
        return e


old = {"decoder/embeddings/weight": ((3, 2), 1, bytes(range(6))),
       "decoder/layer_0/self_attention/linear_0/weight_scale": ((3,), 0, struct.pack("<3f", 0.5, 1, 2)),
       "decoder/layer_1/self_attention/rotary_dim": ((), 3, struct.pack("<i", 0))}
links = {"decoder/projection/weight": "decoder/embeddings/weight"}
want = dict(old)
for i, factor in enumerate((1.0, 8.0)):  # layer 1 is the full-attention one
    want[f"decoder/layer_{i}/self_attention/rotary_scaling_type"] = ((), 1, b"\0")  # int8 RotaryScalingType.Linear
    want[f"decoder/layer_{i}/self_attention/rotary_scaling_factor"] = ((), 0, struct.pack("<f", factor))  # float32
layers = ["sliding_attention", "full_attention"]
config_4b = {"text_config": {"rope_scaling": {"factor": 8.0, "rope_type": "linear"}, "layer_types": layers}}
config_1b = {"rope_scaling": None, "layer_types": layers}  # the 1B: text only, no scaling
made = []


def generator(folder, **kw):
    made.append(ct2_read(folder))
    return "generator"


saved = sys.modules.get("ctranslate2"), sys.modules.get("transformers"), sdp.MILMMT4B_HF_DIR, sdp.MILMMT4B_CT2_DIR, \
    sys.stdout, sys.stderr
disk_usage = sdp.shutil.disk_usage
log = io.StringIO()
box = []  # what the patch of a cut-off model.bin returned
try:
    sys.modules["ctranslate2"] = types.SimpleNamespace(get_cuda_device_count=lambda: 0, Generator=generator)
    sys.modules["transformers"] = fakes["transformers"]
    sys.stdout = sys.stderr = log
    with tempfile.TemporaryDirectory() as hf, tempfile.TemporaryDirectory() as ct2, tempfile.TemporaryDirectory() as one, \
            tempfile.TemporaryDirectory() as full, tempfile.TemporaryDirectory() as v5, \
            tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as cut:
        sdp.MILMMT4B_HF_DIR, sdp.MILMMT4B_CT2_DIR = hf, ct2
        put(hf, "config.json", json.dumps(config_4b).encode())
        put(ct2, "model.bin", ct2_bin(old, links))  # converted by an earlier version
        loaded = p._load_milmmt(big=True)
        patched, left = get(ct2, "model.bin"), sorted(os.listdir(ct2))
        again, unchanged = try_patch(ct2, hf), get(ct2, "model.bin") == patched  # the next start
        put(one, "config.json", json.dumps(config_1b).encode())
        put(one, "model.bin", ct2_bin(old, links))
        plain, plain_unchanged = try_patch(one, one), get(one, "model.bin") == ct2_bin(old, links)
        put(full, "model.bin", ct2_bin(old, links))  # a full disk, and a temp file left by a stop mid-copy
        put(full, "model.bin.tmp", b"half a copy")
        sdp.shutil.disk_usage = lambda folder: types.SimpleNamespace(free=0)
        try:
            no_room = try_patch(full, hf)
        finally:
            sdp.shutil.disk_usage = disk_usage
        full_unchanged, full_files = get(full, "model.bin") == ct2_bin(old, links), sorted(os.listdir(full))
        put(v5, "model.bin", ct2_bin(old, links, version=5))  # another layout
        other, other_unchanged = try_patch(v5, hf), get(v5, "model.bin") == ct2_bin(old, links, version=5)
        cut_bin = ct2_bin(old, {})[:-6]  # stopped 2 bytes into its last value
        put(cut, "model.bin", cut_bin)
        worker = threading.Thread(target=lambda: box.append(try_patch(cut, hf)), daemon=True)  # a hang fails below
        worker.start()
        worker.join(20)
        cut_unchanged, cut_files = get(cut, "model.bin") == cut_bin, sorted(os.listdir(cut))
        os.remove(os.path.join(hf, "config.json"))  # no config to read: it loads as it is
        put(ct2, "model.bin", ct2_bin(old, links))
        no_config = p._load_milmmt(big=True)
finally:
    for k, v in zip(("ctranslate2", "transformers"), saved):
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v
    sdp.MILMMT4B_HF_DIR, sdp.MILMMT4B_CT2_DIR, sys.stdout, sys.stderr = saved[2:]
said = log.getvalue()
assert loaded is not None and made and made[0] == (want, links), f"the 4B loaded without its RoPE scaling: {made}\n" + said
assert left == ["model.bin"], f"a temp file was left: {left}"
assert again is False and unchanged, f"the RoPE scaling was added again: {again}"
assert plain is False and plain_unchanged, f"a model without RoPE scaling was changed: {plain}"
assert no_config is not None and made[1:] == [(old, links)], f"no config.json, and the 4B didn't load: {made[1:]}\n" + said
assert no_room is False and full_unchanged, f"a full disk got a second copy: {no_room}\n" + said
assert full_files == ["model.bin"], f"a temp file left by a stop stayed: {full_files}"
assert other is False and other_unchanged, f"another binary version was changed: {other}"
assert box and isinstance(box[0], EOFError), f"a cut-off model.bin was not refused: {box}"
assert cut_unchanged and cut_files == ["model.bin"], f"a failed copy left its temp file: {cut_files}"


# The conversions. The 1B's reads the original itself.
# The 4B's goes through a text-only copy (7.8 GB): neither that nor the half-made result stays, whether the
# conversion worked, ran out of disk while it converted, or while it wrote the copy. The real loader and text_only run,
# with stand-ins for the engine's downloader, safetensors and ctranslate2's converter.
class SafeOpen:
    def __init__(self, path, framework):
        pass

    def __enter__(self):
        return types.SimpleNamespace(keys=lambda: ["language_model.model.norm", "vision_tower.x"], get_tensor=lambda k: k)

    def __exit__(self, *exc):
        pass


def save_file(tensors, path, metadata):
    with open(path, "wb") as f:
        f.write(json.dumps(tensors).encode())
    if stage == "copy":
        raise OSError(28, "No space left on device")


class Converter:
    def __init__(self, folder, copy_files):
        self.folder = folder
        self.me = self  # objects that point at each other, as a model's parts do: they go only when Python looks for them

    def convert(self, out, quantization, force):
        with open(os.path.join(self.folder, "model.safetensors"), "rb") as f:
            self.weights = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)  # Windows deletes no file that is mapped
        sources.append(self.weights[:])
        told.append(os.path.exists(sdp.PREPARING_FILE))
        os.makedirs(out, exist_ok=force)
        put(out, "model.bin", ct2_bin(old, links))
        if stage == "convert":
            raise OSError(28, "No space left on device")


class Transformers:  # notes whether the app was told by then (PREPARING_FILE): the imports take seconds
    @property
    def AutoTokenizer(self):
        told.append(os.path.exists(sdp.PREPARING_FILE))
        return fakes["transformers"].AutoTokenizer


milmmt = types.SimpleNamespace(download_model=lambda name, force_non_ui_dl: True)
fakes_4b = {"ctranslate2": types.SimpleNamespace(get_cuda_device_count=lambda: 0, Generator=lambda folder, **kw: "generator",
                                                 converters=types.SimpleNamespace(TransformersConverter=Converter)),
            "transformers": Transformers(), "safetensors": types.SimpleNamespace(safe_open=SafeOpen),
            "safetensors.torch": types.SimpleNamespace(save_file=save_file), "Models": types.SimpleNamespace(),
            "Models.TextTranslation": types.SimpleNamespace(texttranslate_milmmt=milmmt)}
saved = {k: sys.modules.get(k) for k in fakes_4b}, sdp.MILMMT4B_HF_DIR, sdp.MILMMT4B_CT2_DIR, sys.stdout, sys.stderr
saved_1b = sdp.MILMMT_HF_DIR, sdp.MILMMT_CT2_DIR, sdp.PREPARING_FILE
log, results, telling = io.StringIO(), {}, {}
try:
    sys.modules.update(fakes_4b)
    sys.stdout = sys.stderr = log
    for stage in "copy", "convert", "done", "1B":
        big = stage != "1B"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as top:
            sources, told = [], []
            sdp.PREPARING_FILE = os.path.join(top, "preparing")  # left behind, it would be in the folder's list below
            sdp.MILMMT4B_HF_DIR = sdp.MILMMT_HF_DIR = os.path.join(top, "hf")
            sdp.MILMMT4B_CT2_DIR = sdp.MILMMT_CT2_DIR = os.path.join(top, "ct2")
            os.mkdir(sdp.MILMMT4B_HF_DIR)
            put(sdp.MILMMT4B_HF_DIR, "config.json", json.dumps(config_4b if big else config_1b).encode())
            put(sdp.MILMMT4B_HF_DIR, "model.safetensors", b"weights")
            loaded = p._load_milmmt(big=big) is not None
            results[stage] = loaded, sources, sorted(os.listdir(top)), get(sdp.MILMMT4B_HF_DIR, "model.safetensors")
            telling[stage] = told
            gc.collect()  # lets go of the files, so that this folder can go
            if stage == "done":  # the next start: nothing to prepare
                told = telling["again"] = []
                p._load_milmmt(big=big)
finally:
    for k, v in saved[0].items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v
    sdp.MILMMT4B_HF_DIR, sdp.MILMMT4B_CT2_DIR, sys.stdout, sys.stderr = saved[1:]
    sdp.MILMMT_HF_DIR, sdp.MILMMT_CT2_DIR, sdp.PREPARING_FILE = saved_1b
said = log.getvalue()
text_weights = [b'{"model.norm": "language_model.model.norm"}']  # the text part only, without its prefix
assert results["done"] == (True, text_weights, ["ct2", "hf"], b"weights"), f"the 4B's conversion: {results['done']}\n" + said
assert results["convert"] == (False, text_weights, ["hf"], b"weights"), f"a failed conversion left files: {results['convert']}\n" + said
assert results["copy"] == (False, [], ["hf"], b"weights"), f"a failed text-only copy stayed: {results['copy']}\n" + said
assert results["1B"] == (True, [b"weights"], ["ct2", "hf"], b"weights"), f"the 1B's conversion: {results['1B']}\n" + said
# the app is told from before the imports until the conversion is over, on the first start only
assert telling == {"copy": [True], "convert": [True, True], "done": [True, True], "again": [False], "1B": [True, True]}, \
    f"when the app hears that the translator is being prepared: {telling}\n" + said


# A MiLMMT that loads but can't translate (no GPU memory left): NLLB takes over, and the words the app looks for are printed
def no_memory(*args):
    raise RuntimeError("CUDA out of memory")


stub = types.SimpleNamespace(fast_model="milmmt", milmmt=None, fast=None, _load_milmmt=lambda big: "MiLMMT",
                             _milmmt_translate=no_memory, _load_fast=lambda: "NLLB", _work_loop=lambda *args: None)
log = io.StringIO()
with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
    sdp.PluginTranslator._fast_loop(stub)
assert stub.fast == "NLLB" and "MiLMMT translator unavailable" in log.getvalue(), f"a MiLMMT that can't translate: {stub.fast}\n" + log.getvalue()


class Stub(sdp.PluginTranslator):
    calls = []
    srcs = {}

    def _fast_loop(self):  # two workers like MiLMMT, no model
        threading.Thread(target=self._work_loop, args=(True, False), daemon=True).start()
        self._work_loop(False, True)

    def _fast_translate(self, text, src):
        self.calls.append(text)
        self.srcs[text] = src
        time.sleep(0.2)
        return "T:" + text

    @staticmethod
    def _languages():  # no engine settings offline
        return JA, "eng_Latn"


JA = "jpn_Jpan"


def wait(done, timeout=5.0):
    """Until done() holds: a slow CI runner gets time, a fast run doesn't sit in fixed sleeps."""
    end = time.monotonic() + timeout
    while not done():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


finals, lives = {}, {}
t = Stub(lambda s, x: lives.__setitem__(s, x), lambda s, x: finals.__setitem__(s, x), None, upgrade=False)
t.submit(1, "A", False, JA); time.sleep(0.05); t.submit(2, "A", True, JA)  # final while the draft is in flight
wait(lambda: 2 in finals)
t.submit(3, "B", False, JA); wait(lambda: 3 in lives); t.submit(4, "B", True, JA)   # final after the draft finished
t.submit(5, "C", True, JA)                                              # nothing to reuse
wait(lambda: 4 in finals and 5 in finals)
assert finals == {2: "T:A", 4: "T:B", 5: "T:C"}, finals
assert t.calls == ["A", "B", "C"], t.calls


class Heard(Stub):  # spoken "Auto": the same text drafted as Japanese and finished as Korean isn't the same line
    order, started, korean = [], threading.Event(), threading.Event()

    def _fast_translate(self, text, src):
        self.started.set()
        if src == JA:
            self.korean.wait(2)  # the Korean line must not wait for this one
        self.order.append(src)
        if src != JA:
            self.korean.set()
        return src + ": " + text


got = {}
h = Heard(got.__setitem__, got.__setitem__, None, upgrade=False)
h.submit(1, "OK", False, JA); h.started.wait(5); h.submit(2, "OK", True, "kor_Hang")
wait(lambda: len(got) == 2)
assert got[2] == "kor_Hang: OK" and h.order == ["kor_Hang", JA], f"it waited for the other language's draft: {got}, {h.order}"
h.submit(3, "OK", True, "kor_Hang"); h.submit(4, "OK", True, JA)          # the draft is done: only its own language reuses it
wait(lambda: len(got) == 4)
assert (got[3], got[4], len(h.order)) == ("kor_Hang: OK", "jpn_Jpan: OK", 3), f"a draft reused in another language: {got}, {h.order}"
h.submit(5, "OK", False, JA)                                              # a draft that goes back to an earlier wording
wait(lambda: 5 in got)
assert (got[5], len(h.order)) == ("jpn_Jpan: OK", 3), f"an earlier draft translated again: {got}, {h.order}"

gpath = os.path.join(os.environ.get("TEMP", "."), "wt-test-glossary.txt")
with open(gpath, "w", encoding="utf-8") as f:
    f.write("# a comment\nクロニー = Kronii\nスパチャ = スーパーチャット\nAWS = Amazon Web Services\ncooper netties = Kubernetes\n")
t.glossary_file = gpath  # the shipped glossary.txt is only a template
assert sdp.load_glossary(gpath)("Laws on aws, AWSの話, Cooper Netties.") == "Laws on Amazon Web Services, Amazon Web Servicesの話, Kubernetes.", \
    sdp.load_glossary(gpath)("Laws on aws, AWSの話, Cooper Netties.")  # whole Latin words in any case; inside Japanese too
assert sdp.load_glossary(os.devnull) is None
with open(gpath + ".sjis", "w", encoding="cp932") as f:  # Notepad's ANSI on a Japanese PC: not UTF-8
    f.write("クロニー = Kronii\n")
assert sdp.load_glossary(gpath + ".sjis") is None and sdp.load_fake_lines(gpath + ".sjis") == set()
t.submit(6, "クロニーとスパチャ", True, JA)                               # glossary.txt applied before translation
wait(lambda: 6 in finals)
assert finals[6] == "T:Kroniiとスーパーチャット", finals[6]
t.submit(10, "we run cooper netties", True, "eng_Latn")                   # and for every spoken language
wait(lambda: 10 in finals)
assert finals[10] == "T:we run Kubernetes", finals[10]
with open(gpath, "a", encoding="utf-8") as f:
    f.write("ぺこら = Pekora\n")                                    # the app's Your words saved a new word...
os.utime(gpath, (time.time() + 5, time.time() + 5))
t.submit(11, "ぺこらとクロニー", True, JA)                                # ...used from the next line, no restart
wait(lambda: 11 in finals)
assert finals[11] == "T:PekoraとKronii", finals[11]
t.submit(7, "D", True, JA); t.submit(8, "E", True, JA)                     # E waits while D translates...
t.submit(9, "F", True, "kor_Hang")                                  # ...then Whisper hears Korean
wait(lambda: 9 in finals)
assert (t.srcs["D"], t.srcs["E"], t.srcs["F"]) == ("jpn_Jpan", "jpn_Jpan", "kor_Hang"), t.srcs


order = []
a = Stub(None, lambda s, x: order.append((s, x)), None, upgrade=False)
a.glossary_file = gpath
a.submit(1, "N1", True, JA); a.submit(2, "[AWS]", True, sdp.AS_SAID)    # not translated, but after the line before it
wait(lambda: len(order) == 2)
assert order == [(1, "T:N1"), (2, "[AWS]")] and "[AWS]" not in a.calls, (order, a.calls)


class Big(Stub):  # a good pass that takes any language
    def _load_milmmt(self, big=False, threads=None):
        return object()

    def _milmmt_translate(self, text, src, trg=None, model=None):
        return "B:" + text


order = []
a = Big(None, None, lambda s, x: order.append((s, x)), upgrade=True, upgrade_model="milmmt4b")
wait(lambda: a.good_ready)
a.submit(1, "N2", True, JA); a.submit(2, "[music]", True, sdp.AS_SAID)
wait(lambda: len(order) == 2)
assert order == [(1, "B:N2"), (2, "[music]")], f"a line shown as said was translated: {order}"


class NoFast(Stub):  # the fast translator failed to load; LFM2 (Japanese<->English only) re-translates finals
    def _fast_translate(self, text, src):
        return None

    def _load_lfm2(self):
        return object()

    def _lfm2_translate(self, text, trg):
        return "L:" + text


ups = []
u = NoFast(None, None, lambda old, x: ups.append((old, x)), upgrade=True)
u.submit(1, "G", True, "kor_Hang"); u.submit(2, "H", True, JA)          # LFM2 can't do Korean: the source text shows
wait(lambda: len(ups) == 2)
assert ups == [(1, "G"), (2, "L:H")], ups


class Both(Stub):  # Fast mode: NLLB, then LFM2 for Japanese<->English; only one version of a line ever shows
    def _load_lfm2(self):
        return object()

    def _lfm2_translate(self, text, trg):
        return "L:" + text


early, ups = {}, []
f = Both(None, lambda s, x: early.__setitem__(s, x), lambda old, x: ups.append((old, x)), upgrade=True)
wait(lambda: f.good_ready)
f.submit(1, "R", True, JA); f.submit(2, "S", True, "kor_Hang")    # Korean: LFM2 can't, the fast text shows
wait(lambda: len(ups) == 2)
assert early == {} and ups == [(1, "L:R"), (2, "T:S")], (early, ups)


class NoneLoads(Stub):  # neither translator works: every final still shows, as its source text
    def _fast_translate(self, text, src):
        return None

    def _load_lfm2(self):
        time.sleep(0.3)  # a final queues for it while it loads
        return None


shown, gave_up = {}, []
n = NoneLoads(None, lambda s, x: shown.__setitem__(s, x), lambda old, x: gave_up.append((old, x)), upgrade=True)
n.submit(1, "K", True, JA)                          # queued for the good pass, which then fails to load
wait(lambda: gave_up)
n.submit(2, "M", True, JA)                          # after it gave up: shown right away
wait(lambda: shown)
assert gave_up == [(1, "K")] and shown == {2: "M"}, (gave_up, shown)

bad = {}


def show_once_bad(s, x):  # the display fails on one line: the next lines must still show
    if x == "T:P":
        raise RuntimeError("display failed")
    bad[s] = x


b = Stub(None, show_once_bad, None, upgrade=False)
b.submit(1, "P", True, JA); b.submit(2, "Q", True, JA)
wait(lambda: bad)
assert bad == {2: "T:Q"}, bad


class Quick(Both):  # Fast mode with a fast pass that takes no time: the test decides what waits for what
    def _fast_translate(self, text, src):
        return "T:" + text


def queued(translator):
    with translator.cv:
        return len(translator.upgrades)


loading, ups = threading.Event(), []


class Downloads(Quick):
    def _load_lfm2(self):
        loading.wait(20)
        return object()

    def _fast_translate(self, text, src):
        return "" if text == "V0" else super()._fast_translate(text, src)


d = Downloads(None, None, lambda seq, x: ups.append((seq, x)), upgrade=True)
d.submit(1, "V1", True, JA)
time.sleep(0.5)
assert ups == [(1, "T:V1")], f"a line waits for a good pass that is still downloading: {ups}"
d.submit(2, "V0", True, JA)
time.sleep(0.5)
assert len(ups) == 1, f"a line with an empty first translation shows as nothing: {ups}"
held = []
h = Downloads(None, None, lambda seq, x: held.append((seq, x)), upgrade=True)
h.submit(1, "V0", True, JA)
h.submit(2, "V1", True, JA)
time.sleep(0.5)
assert held == [(1, "V0"), (2, "T:V1")], f"a line with no first translation holds back the next ones: {held}"
loading.set()
wait(lambda: d.good_ready)
d.submit(3, "V2", True, JA)
wait(lambda: len(ups) == 3)
assert ups[1:] == [(2, "L:V0"), (3, "L:V2")], ups


def outrun(fast):
    """Speech outruns the good pass: it still holds line 1 while lines 2 to 4 pass the fast worker."""
    holding, release, order = threading.Event(), threading.Event(), []

    class Behind(Quick):
        def _fast_translate(self, text, src):
            return "T:" + text if fast else fast

        def _lfm2_translate(self, text, trg):
            if text == "W1":
                holding.set()
                release.wait(5)
            return "L:" + text

    s = Behind(None, None, lambda seq, x: order.append((seq, x)), upgrade=True)
    wait(lambda: s.good_ready)
    s.submit(1, "W1", True, JA)
    assert holding.wait(5), "the good pass never took line 1"
    for i in (2, 3, 4):
        s.submit(i, f"W{i}", True, JA)
    wait(lambda: order or queued(s) == 3)
    assert not order, f"a later line showed before line 1: {order}"
    release.set()
    wait(lambda: len(order) == 4)
    return order


got = outrun(True)  # in order, and caught up: line 2 had two more behind it, so it shows its fast text
assert got == [(1, "L:W1"), (2, "T:W2"), (3, "L:W3"), (4, "L:W4")], f"out of order, or not caught up: {got}"
for none in (None, ""):  # no fast text to fall back on: every line still gets the good pass
    got = outrun(none)
    assert got == [(1, "L:W1"), (2, "L:W2"), (3, "L:W3"), (4, "L:W4")], f"no fast text, but no good pass: {got}"


def late_line_first(loads):
    """The fast worker is still showing late line 1 when the good pass finishes loading, or fails to."""
    in_show, go, seen = threading.Event(), threading.Event(), []

    class Loading(Quick):
        def _load_lfm2(self):
            in_show.wait(5)
            return object() if loads else None

    def show(seq, text):
        if seq == 1:
            in_show.set()
            go.wait(5)
        seen.append(seq)

    late = Loading(None, None, show, upgrade=True)
    late.good_ready = True  # as if between two lines: only then do lines queue up behind one that shows
    for i in (1, 2, 3):
        late.submit(i, f"X{i}", True, JA)  # the third one makes line 1 late: it shows its fast text
    assert in_show.wait(5), "line 1 never showed"
    time.sleep(0.3)  # time for a later line to slip past it
    go.set()
    wait(lambda: len(seen) == 3)
    assert seen == [1, 2, 3], f"good pass {'loaded' if loads else 'failed to load'}, lines out of order: {seen}"


late_line_first(True)
late_line_first(False)


def gave_up_with_lines_waiting():
    """The good pass fails to load while lines 1 and 2 wait for it. Line 3, spoken after, shows after them."""
    failing, in_show, go, seen = threading.Event(), threading.Event(), threading.Event(), []

    class Fails(Quick):
        def _fast_translate(self, text, src):
            return None if text == "Z1" else "T:" + text

        def _load_lfm2(self):
            failing.wait(5)
            return None

    def show(seq, text):
        if seq == 1:
            in_show.set()
            go.wait(5)
        seen.append(seq)

    g = Fails(None, show, show, upgrade=True)
    g.good_ready = True  # as if loaded: only then do two lines wait
    g.submit(1, "Z1", True, JA); g.submit(2, "Z2", True, JA)
    wait(lambda: queued(g) == 2)
    failing.set()
    assert in_show.wait(5), "line 1 never showed"
    g.submit(3, "Z3", True, JA)
    time.sleep(0.3)  # time for line 3 to slip past them
    go.set()
    wait(lambda: len(seen) == 3)
    assert seen == [1, 2, 3], f"lines spoken after a failed load showed first: {seen}"


gave_up_with_lines_waiting()

after_bad = []


def show_bad_first(seq, x):  # as show_once_bad, on the good pass's thread
    if seq == 1:
        raise RuntimeError("display failed")
    after_bad.append(seq)


e = Quick(None, None, show_bad_first, upgrade=True)
e.submit(1, "Y1", True, JA); e.submit(2, "Y2", True, JA)
wait(lambda: after_bad)
assert after_bad == [2], after_bad


class Leaks(Quick):  # each error quotes the caption, as a model's or the display's error message might
    def _fast_translate(self, text, src):
        if "fastfail" in text:
            raise RuntimeError(text)
        return "T:" + text

    def _lfm2_translate(self, text, trg):
        if "goodfail" in text:
            raise RuntimeError(text)
        return "L:" + text


def show_leaks(seen):
    def show(seq, x):
        if "showfail" in x:
            raise RuntimeError(x)
        seen.append(seq)
    return show


# An error on a line's way to the screen is printed to the console, which captions.ps1 copies to the log: its kind
# and place only, never its message (one case for each place that catches one)
log, real = io.StringIO(), (sys.stdout, sys.stderr)
sys.stdout = sys.stderr = log
try:
    one, two = [], []
    p = Leaks(None, show_leaks(one), None, upgrade=False)
    p.submit(1, "hidden fastfail", True, JA)  # the fast pass fails: the source text shows
    p.submit(2, "hidden showfail", True, JA)  # the display fails (_work_loop)
    p.submit(3, "fine", True, JA)
    wait(lambda: len(one) == 2)
    q = Leaks(None, None, show_leaks(two), upgrade=True)
    wait(lambda: q.good_ready)
    q.submit(1, "hidden goodfail", True, JA)  # the good pass fails: the fast text shows
    wait(lambda: two)
    q.submit(2, "hidden showfail", True, JA)  # the display fails (_show_queued)
    q.submit(3, "fine", True, JA)
    wait(lambda: len(two) == 2)
finally:
    sys.stdout, sys.stderr = real
said = log.getvalue()
assert one == [1, 3] and two == [1, 3], (one, two)
assert "hidden" not in said, "a caption reached the log:\n" + said
assert said.count("SubtitleDisplayPlugin: RuntimeError at ") == 4, said
assert "_good_loop:" in said and "_show_queued:" in said, said
print("OK")
