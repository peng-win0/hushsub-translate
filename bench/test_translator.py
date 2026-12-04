# Offline check: a final equal to a recent or in-flight draft reuses that draft's translation (no second model run),
# and a queued line keeps the language it was spoken in when spoken "Auto" switches.
# usage: python bench/test_translator.py
import importlib.util, os, sys, threading, time, types

sys.modules["Plugins"] = types.SimpleNamespace(Base=object)
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Plugins", "subtitle_display_plugin.py")
spec = importlib.util.spec_from_file_location("sdp", path)
sdp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sdp)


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


def outrun(fast_works):
    """Speech outruns the good pass: it still holds line 1 while lines 2 to 4 pass the fast worker."""
    holding, release, order = threading.Event(), threading.Event(), []

    class Behind(Quick):
        def _fast_translate(self, text, src):
            return "T:" + text if fast_works else None

        def _lfm2_translate(self, text, trg):
            if text == "W1":
                holding.set()
                release.wait(5)
            return "L:" + text

    s = Behind(None, None, lambda seq, x: order.append((seq, x)), upgrade=True)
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
got = outrun(False)  # no fast text to fall back on: every line still gets the good pass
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
        def _load_lfm2(self):
            failing.wait(5)
            return None

    def show(seq, text):
        if seq == 1:
            in_show.set()
            go.wait(5)
        seen.append(seq)

    g = Fails(None, show, show, upgrade=True)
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
print("OK")
